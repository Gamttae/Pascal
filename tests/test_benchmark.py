"""TDD for eval.benchmark: scoring, resume, error isolation."""
import json
import hashlib
import os
import subprocess
import sys
import sqlite3
import threading
from decimal import Decimal
from dataclasses import replace
from pathlib import Path

import pytest

from eval import benchmark as bench
from eval.ground_truth import GroundTruthIssue
from engine.schema import Comment
from engine.config import Route, Settings
from delivery.store import BudgetExceeded, DeliveryStore
from engine.budget import SpendAttemptUnsettled


@pytest.fixture(autouse=True)
def _benchmark_spend_ledger_isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(
        bench,
        "DEFAULT_BENCHMARK_SPEND_DB",
        tmp_path / "benchmark-spend.sqlite3",
    )
    bench._ensure_benchmark_spend_ledger()


def _c(
    path="src/a.py", line=11, sev="major", title="lock dropped before read", conf=0.9
):
    return Comment(path=path, line=line, severity=sev, category="concurrency",
                   title=title, body="the map read races the writer", confidence=conf)


PR = {
    "number": 42,
    "title": "fix cache",
    "body": "",
    "base_sha": "b" * 40,
    "head_sha": "c" * 40,
    "files": [
        {
            "path": "src/a.py",
            "patch": "@@ -8,5 +10,5 @@ def f():\n ctx\n-old\n+new\n ctx",
        },
        {"path": "src/b.py", "patch": "@@ -3,2 +3,2 @@ def h():\n ctx\n+added"},
    ],
    "line_comments": [
        {
            "path": "src/a.py",
            "line": 12,
            "user": "alice",
            "body": "This drops the lock before the map read, so two goroutines "
            "can see a torn view of the cache",
        },
        {
            "path": "src/b.py",
            "line": 5,
            "user": "carol",
            "body": "The cleanup loop never releases the connection pool, so each "
            "request leaks a socket until the process restarts",
        },
        {"path": "src/a.py", "line": 30, "user": "dependabot[bot]", "body": "bump"},
    ],
    "reviews": [{"state": "APPROVED", "user": "bob", "body": "LGTM, ship it"}],
}

def _persist_test_benchmark_scope(run_identity, manifest_entries, experiment_id):
    scope = {
        "run_tag": run_identity["run_tag"],
        "experiment_id": experiment_id,
        "spend_ledger_id": run_identity["ledger_id"],
        "repo_context": run_identity["repo_context"],
        "manifest": sorted(
            [
                {
                    "repo": entry["repo"],
                    "number": entry["number"],
                    "base_sha": entry["base_sha"],
                    "head_sha": entry["head_sha"],
                }
                for entry in manifest_entries
            ],
            key=lambda entry: (entry["repo"], entry["number"]),
        ),
    }
    for key in ("spend_cap_id", "budget_manifest_sha256"):
        if key in run_identity:
            scope[key] = run_identity[key]
    scope_json = json.dumps(scope, sort_keys=True, separators=(",", ":"))
    run_identity["scope_sha256"] = hashlib.sha256(scope_json.encode()).hexdigest()
    conn = sqlite3.connect(bench.DEFAULT_BENCHMARK_SPEND_DB)
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS benchmark_spend_scopes "
            "(run_tag TEXT PRIMARY KEY, scope_sha256 TEXT NOT NULL, scope_json TEXT)"
        )
        conn.execute(
            "INSERT INTO benchmark_spend_scopes "
            "(run_tag, scope_sha256, scope_json) VALUES (?, ?, ?)",
            (run_identity["run_tag"], run_identity["scope_sha256"], scope_json),
        )
        conn.commit()
    finally:
        conn.close()

def _openrouter_test_settings(*, repo_context=False):
    base_url = "https://openrouter.ai/api/v1"
    settings = Settings(
        base_url=base_url,
        api_key="test-key",
        model="z-ai/glm-5.3-flash",
        min_confidence=0.5,
        allow_nits=False,
        repo_context=repo_context,
        routes=(Route("openrouter", base_url, ("z-ai/glm-5.3-flash",), "test-key"),),
    )
    return bench.pin_benchmark_provider(settings, "provider-a")


def _seed_attested_run(
    *,
    experiment_id,
    run_tag,
    manifest_entries,
    settings,
    experiment_budget_usd="1.00",
    review_budget_usd="0.10",
    spend_cap_id=None,
    budget_manifest_sha256=None,
    max_rpc_cost_usd=None,
):
    spend = bench.BenchmarkSpend(
        experiment_id=experiment_id,
        spend_cap_id=spend_cap_id,
        experiment_budget_usd=experiment_budget_usd,
        run_tag=run_tag,
        review_budget_usd=review_budget_usd,
        max_completion_tokens=1024,
        max_rpc_cost_usd=max_rpc_cost_usd,
        budget_manifest_sha256=budget_manifest_sha256,
        manifest_entries=manifest_entries,
        settings=settings,
    )
    records = []
    for entry in manifest_entries:
        pr = {
            **PR,
            "number": entry["number"],
            "base_sha": entry["base_sha"],
            "head_sha": entry["head_sha"],
        }
        budget = spend.for_pr(entry["repo"], entry["number"], pr)
        attempt_id = f"offline-{run_tag}-{entry['number']}"
        fingerprint = hashlib.sha256(attempt_id.encode()).hexdigest()
        reservation = budget.max_rpc_cost_usd or Decimal("0.01")
        reservation = min(reservation, Decimal(str(review_budget_usd)))
        assert budget.reserve(
            attempt_id,
            reservation,
            request_fingerprint=fingerprint,
        )
        budget.settle(
            attempt_id,
            Decimal("0.0001"),
            details={
                "request_fingerprint": fingerprint,
                "requested_model": settings.model,
                "requested_provider": spend.provider_label,
                "model": settings.model,
                "provider": spend.provider_label,
                "quantization": "fp8" if "openrouter" in settings.base_url else "fp16",
                "price_policy_id": spend.price_policy_id,
                "cost_basis": "offline_test_usage",
                "prompt_tokens": 12,
                "completion_tokens": 3,
                "actual_cost_usd": "0.0001",
                "attestation_valid": True,
            },
        )
        attestation = spend.attestation(budget)
        assert attestation is not None
        records.append({
            "repo": entry["repo"],
            "number": entry["number"],
            "repo_base_sha": entry["base_sha"],
            "repo_head_sha": entry["head_sha"],
            "status": "ok",
            "benchmark_run": dict(spend.run_identity),
            "engine_comments": [],
            "matched": [],
            "gt_issues": [{
                "id": "offline-issue",
                "kind": "body",
                "line": None,
                "severity": "high",
                "title": "Offline issue",
                "description": "A verified offline ground-truth issue",
                "files": [],
                "matched": False,
            }],
            "metrics": {
                "engine_comments": 0,
                "matched": 0,
                "nits": 0,
                "gt_issues": 1,
                "matched_gt": 0,
                "precision": 0.0,
                "recall": 0.0,
            },
            "spend_attestation": attestation,
        })
    return spend, records


SETTINGS = None  # constructed lazily via a stub


class _Settings:
    model = "test-model"
    min_confidence = 0.7
    reasoning = None
    repo_context = False


def test_benchmark_spend_is_durable_and_bound_to_run_and_source(tmp_path):
    base_url = "https://openrouter.ai/api/v1"
    settings = Settings(
        base_url=base_url,
        api_key="test-key",
        model="z-ai/glm-5.3-flash",
        min_confidence=0.5,
        allow_nits=False,
        routes=(Route(
            provider="explicit",
            base_url=base_url,
            models=("z-ai/glm-5.3-flash",),
            api_key="test-key",
        ),),
    )
    pinned = bench.pin_benchmark_provider(settings, "provider-a")
    spend = bench.BenchmarkSpend(
        experiment_id="week35",
        experiment_budget_usd="1.00",
        run_tag="week35-prompt-v1",
        review_budget_usd="0.02",
        max_completion_tokens=1024,
        manifest_entries=[{
            "repo": "o/r", "number": 42,
            "base_sha": PR["base_sha"], "head_sha": PR["head_sha"],
        }],
        settings=pinned,
    )

    first = spend.for_pr("o/r", 42, PR)
    second = spend.for_pr("o/r", 42, PR)

    assert first.job_id == second.job_id
    assert first.max_completion_tokens == 1024
    assert first.ledger.spend_state(first.job_id)["limit_usd"] == "0.02"
    assert pinned.routes[0].allowed_providers == ("provider-a",)

    changed_base = {**PR, "base_sha": "d" * 40}
    with pytest.raises(ValueError, match="frozen benchmark manifest"):
        spend.for_pr("o/r", 42, changed_base)


def test_benchmark_spend_scope_prevents_manifest_and_cap_drift(tmp_path):
    base_url = "https://openrouter.ai/api/v1"
    settings = Settings(
        base_url=base_url,
        api_key="test-key",
        model="z-ai/glm-5.3-flash",
        min_confidence=0.5,
        allow_nits=False,
        routes=(Route("explicit", base_url, ("z-ai/glm-5.3-flash",), "test-key",
                      ("provider-a",)),),
    )
    args = {
        "experiment_id": "week35",
        "experiment_budget_usd": "1.00",
        "run_tag": "week35-prompt-v1",
        "review_budget_usd": "0.02",
        "max_completion_tokens": 1024,
        "manifest_entries": [{
            "repo": "o/r", "number": 42,
            "base_sha": PR["base_sha"], "head_sha": PR["head_sha"],
        }],
        "settings": settings,
    }
    bench.BenchmarkSpend(**args)

    with pytest.raises(ValueError, match="scope does not match"):
        bench.BenchmarkSpend(**{**args, "manifest_entries": [{
            "repo": "o/r", "number": 43,
            "base_sha": PR["base_sha"], "head_sha": PR["head_sha"],
        }]})

    with pytest.raises(ValueError, match="scope does not match"):
        bench.BenchmarkSpend(**{**args, "review_budget_usd": "0.03"})

    with pytest.raises(ValueError, match="shared spend cap is immutable"):
        bench.BenchmarkSpend(**{**args, "experiment_budget_usd": "1.01"})

    with pytest.raises(ValueError, match="experiment scope does not match"):
        bench.BenchmarkSpend(
            **{
                **args,
                "run_tag": "week35-context-v1",
                "manifest_entries": [{
                    "repo": "o/r", "number": 43,
                    "base_sha": PR["base_sha"], "head_sha": PR["head_sha"],
                }],
            }
        )

    with pytest.raises(ValueError, match="scope does not match"):
        bench.BenchmarkSpend(
            **{**args, "settings": replace(settings, max_blended_rate=0.31)}
        )

    alternate_model_route = replace(
        settings.routes[0], models=("other/model",)
    )
    alternate_provider_route = replace(
        settings.routes[0], allowed_providers=("provider-b",)
    )
    for run_tag, changed_settings in (
        (
            "week35-context-model-v1",
            replace(settings, model="other/model", routes=(alternate_model_route,)),
        ),
        (
            "week35-context-provider-v1",
            replace(settings, routes=(alternate_provider_route,)),
        ),
    ):
        with pytest.raises(ValueError, match="experiment scope does not match"):
            bench.BenchmarkSpend(
                **{**args, "run_tag": run_tag, "settings": changed_settings}
            )


def test_benchmark_experiment_scope_binds_effective_temperature_policy(monkeypatch):
    route = Route(
        provider="openai",
        base_url="https://api.openai.com/v1",
        models=("gpt-6-luna",),
        api_key="test-key",
    )
    settings = Settings(
        base_url=route.base_url,
        api_key=route.api_key,
        model=route.model,
        min_confidence=0.5,
        allow_nits=False,
        reasoning="medium",
        routes=(route,),
    )
    args = {
        "experiment_id": "temperature-scope",
        "experiment_budget_usd": "1.00",
        "run_tag": "temperature-prompt-v1",
        "review_budget_usd": "0.02",
        "max_completion_tokens": 1024,
        "manifest_entries": [{
            "repo": "o/r", "number": 42,
            "base_sha": PR["base_sha"], "head_sha": PR["head_sha"],
        }],
        "settings": settings,
    }
    bench.BenchmarkSpend(**args)

    monkeypatch.setattr(
        bench.providers,
        "chat_temperature_for_request",
        lambda *_: 0,
    )
    with pytest.raises(ValueError, match="experiment scope does not match"):
        bench.BenchmarkSpend(**{**args, "run_tag": "temperature-context-v1"})


def test_closed_benchmark_experiment_cannot_resume_or_release_reservations():
    base_url = "https://openrouter.ai/api/v1"
    settings = Settings(
        base_url=base_url,
        api_key="test-key",
        model="z-ai/glm-5.3-flash",
        min_confidence=0.5,
        allow_nits=False,
        routes=(Route("openrouter", base_url, ("z-ai/glm-5.3-flash",), "test-key"),),
    )
    args = {
        "experiment_id": "week35-v1",
        "experiment_budget_usd": "1.00",
        "run_tag": "week35-prompt-v1",
        "review_budget_usd": "0.50",
        "max_completion_tokens": 1024,
        "manifest_entries": [{
            "repo": "o/r", "number": 42,
            "base_sha": PR["base_sha"], "head_sha": PR["head_sha"],
        }],
        "settings": bench.pin_benchmark_provider(settings, "provider-a"),
    }
    spend = bench.BenchmarkSpend(**args)
    budget = spend.for_pr("o/r", 42, PR)
    budget.reserve("ambiguous-attempt", Decimal("0.20"), request_fingerprint="b" * 64)
    later_job = spend.store.enqueue_review(
        delivery_id="later-after-close",
        payload_sha256="f" * 64,
        repo="o/r",
        number=43,
        head_sha="e" * 40,
        installation_id=1,
        prompt_version="closed-cap-test",
    )
    spend.store.set_review_budget(
        later_job.job_id, "0.50", spend_cap_id="week35-v1"
    )

    bench.close_benchmark_experiment("week35-v1")
    assert bench.main(["--close-experiment", "week35-v1"]) == 0

    assert spend.store.spend_state(budget.job_id)["reserved_usd"] == "0.20"
    with pytest.raises(BudgetExceeded, match="route experiment binding"):
        spend.store.reserve_attempt(later_job.job_id, "after-close", "0.01")
    with pytest.raises(ValueError, match="closed"):
        bench.BenchmarkSpend(**args)


def test_closed_shared_route_rejects_stale_budget_reservation():
    base_url = "https://openrouter.ai/api/v1"
    settings = Settings(
        base_url=base_url,
        api_key="test-key",
        model="z-ai/glm-5.3-flash",
        min_confidence=0.5,
        allow_nits=False,
        routes=(Route("openrouter", base_url, ("z-ai/glm-5.3-flash",), "test-key"),),
    )
    entry = {
        "repo": "o/r",
        "number": 42,
        "base_sha": PR["base_sha"],
        "head_sha": PR["head_sha"],
    }
    spend = bench.BenchmarkSpend(
        experiment_id="route-closed-v1",
        spend_cap_id="campaign-route-close-v1",
        experiment_budget_usd="300.00",
        run_tag="route-closed-v1",
        review_budget_usd="0.50",
        max_completion_tokens=1024,
        max_rpc_cost_usd="0.50",
        budget_manifest_sha256="a" * 64,
        manifest_entries=[entry],
        settings=bench.pin_benchmark_provider(settings, "provider-a"),
    )
    budget = spend.for_pr("o/r", 42, PR)

    assert bench.close_benchmark_experiment("route-closed-v1") is True
    assert spend.store.spend_cap_state("campaign-route-close-v1")["closed"] is False
    with pytest.raises(BudgetExceeded, match="experiment.*closed"):
        budget.reserve("after-route-close", Decimal("0.50"))


def test_closing_route_that_names_shared_cap_keeps_other_route_open():
    entry = {
        "repo": "o/r", "number": 42,
        "base_sha": PR["base_sha"], "head_sha": PR["head_sha"],
    }
    settings = _openrouter_test_settings()
    manifest_sha256 = "a" * 64
    route_a, _ = _seed_attested_run(
        experiment_id="route-a-v1",
        run_tag="route-a-v1",
        manifest_entries=[entry],
        settings=settings,
        experiment_budget_usd="300.00",
        review_budget_usd="0.50",
        spend_cap_id="route-b-v1",
        budget_manifest_sha256=manifest_sha256,
        max_rpc_cost_usd="0.50",
    )
    _seed_attested_run(
        experiment_id="route-b-v1",
        run_tag="route-b-v1",
        manifest_entries=[entry],
        settings=settings,
        experiment_budget_usd="300.00",
        review_budget_usd="0.50",
        budget_manifest_sha256=manifest_sha256,
        max_rpc_cost_usd="0.50",
    )

    assert bench.close_benchmark_experiment("route-b-v1") is True
    assert route_a.store.spend_cap_state("route-b-v1")["closed"] is False
    later_budget = route_a.for_pr("o/r", 42, PR)
    assert later_budget.reserve("route-a-after-close", Decimal("0.001"))


def test_legacy_self_cap_is_backfilled_before_campaign_manifest_promotion():
    entry = {
        "repo": "o/r", "number": 42,
        "base_sha": PR["base_sha"], "head_sha": PR["head_sha"],
    }
    settings = _openrouter_test_settings()
    _seed_attested_run(
        experiment_id="legacy-route-v1",
        run_tag="legacy-route-v1",
        manifest_entries=[entry],
        settings=settings,
        experiment_budget_usd="1.00",
        review_budget_usd="0.10",
    )
    with sqlite3.connect(bench.DEFAULT_BENCHMARK_SPEND_DB) as conn:
        conn.execute(
            "DELETE FROM benchmark_spend_experiment_caps WHERE experiment_id = ?",
            ("legacy-route-v1",),
        )

    with pytest.raises(ValueError, match="cannot bind campaign cap after an unbound experiment"):
        bench.BenchmarkSpend(
            experiment_id="new-route-v1",
            spend_cap_id="legacy-route-v1",
            experiment_budget_usd="1.00",
            run_tag="new-route-v1",
            review_budget_usd="0.10",
            max_completion_tokens=1024,
            max_rpc_cost_usd="0.50",
            budget_manifest_sha256="a" * 64,
            manifest_entries=[entry],
            settings=settings,
        )


def test_closing_legacy_self_cap_keeps_mapped_route_open():
    entry = {
        "repo": "o/r", "number": 42,
        "base_sha": PR["base_sha"], "head_sha": PR["head_sha"],
    }
    _seed_attested_run(
        experiment_id="legacy-route-v1",
        run_tag="legacy-route-v1",
        manifest_entries=[entry],
        settings=_openrouter_test_settings(),
        experiment_budget_usd="1.00",
        review_budget_usd="0.10",
    )
    with sqlite3.connect(bench.DEFAULT_BENCHMARK_SPEND_DB) as conn:
        conn.execute(
            "DELETE FROM benchmark_spend_experiment_caps WHERE experiment_id = ?",
            ("legacy-route-v1",),
        )
        conn.execute(
            "INSERT INTO benchmark_spend_experiments "
            "(experiment_id, scope_sha256, status) VALUES (?, ?, 'open')",
            ("new-route-v1", "c" * 64),
        )
        conn.execute(
            "INSERT INTO benchmark_spend_experiment_caps VALUES (?, ?)",
            ("new-route-v1", "legacy-route-v1"),
        )

    assert bench.close_benchmark_experiment("legacy-route-v1") is True
    store = DeliveryStore(bench.DEFAULT_BENCHMARK_SPEND_DB)
    assert store.spend_cap_state("legacy-route-v1")["closed"] is False
    with sqlite3.connect(bench.DEFAULT_BENCHMARK_SPEND_DB) as conn:
        route_state = conn.execute(
            "SELECT status FROM benchmark_spend_experiments WHERE experiment_id = ?",
            ("new-route-v1",),
        ).fetchone()
        legacy_mapping = conn.execute(
            "SELECT spend_cap_id FROM benchmark_spend_experiment_caps "
            "WHERE experiment_id = ?",
            ("legacy-route-v1",),
        ).fetchone()
    assert route_state == ("open",)
    assert legacy_mapping == ("legacy-route-v1",)


def test_close_experiment_waits_for_active_run_lock(tmp_path):
    base_url = "https://openrouter.ai/api/v1"
    settings = Settings(
        base_url=base_url,
        api_key="test-key",
        model="z-ai/glm-5.3-flash",
        min_confidence=0.5,
        allow_nits=False,
        routes=(Route("openrouter", base_url, ("z-ai/glm-5.3-flash",), "test-key"),),
    )
    entry = {
        "repo": "o/r", "number": 42,
        "base_sha": PR["base_sha"], "head_sha": PR["head_sha"],
    }
    experiment_id = "route-close-lock-v1"
    spend = bench.BenchmarkSpend(
        experiment_id=experiment_id,
        spend_cap_id="campaign-close-lock-v1",
        experiment_budget_usd="300.00",
        run_tag=experiment_id,
        review_budget_usd="0.50",
        max_completion_tokens=1024,
        max_rpc_cost_usd="0.50",
        budget_manifest_sha256="a" * 64,
        manifest_entries=[entry],
        settings=bench.pin_benchmark_provider(settings, "provider-a"),
    )
    close_started = threading.Event()
    close_done = threading.Event()
    close_errors = []

    def close_route():
        close_started.set()
        try:
            bench.close_benchmark_experiment(experiment_id)
        except Exception as exc:
            close_errors.append(exc)
        finally:
            close_done.set()

    with bench._benchmark_run_lock(
        experiment_id,
        tmp_path / "route.jsonl",
        spend.spend_cap_id,
        experiment_id=experiment_id,
    ):
        closer = threading.Thread(target=close_route)
        closer.start()
        assert close_started.wait(1)
        assert not close_done.wait(0.1)

    closer.join(2)
    assert close_done.is_set()
    assert not close_errors


def test_close_campaign_cap_waits_for_active_route_run_lock(tmp_path):
    base_url = "https://openrouter.ai/api/v1"
    settings = Settings(
        base_url=base_url,
        api_key="test-key",
        model="z-ai/glm-5.3-flash",
        min_confidence=0.5,
        allow_nits=False,
        routes=(Route("openrouter", base_url, ("z-ai/glm-5.3-flash",), "test-key"),),
    )
    entry = {
        "repo": "o/r", "number": 42,
        "base_sha": PR["base_sha"], "head_sha": PR["head_sha"],
    }
    spend = bench.BenchmarkSpend(
        experiment_id="route-cap-close-v1",
        spend_cap_id="campaign-cap-close-v1",
        experiment_budget_usd="300.00",
        run_tag="route-cap-close-v1",
        review_budget_usd="0.50",
        max_completion_tokens=1024,
        max_rpc_cost_usd="0.50",
        budget_manifest_sha256="a" * 64,
        manifest_entries=[entry],
        settings=bench.pin_benchmark_provider(settings, "provider-a"),
    )
    close_started = threading.Event()
    close_done = threading.Event()
    close_errors = []

    def close_cap():
        close_started.set()
        try:
            bench.close_benchmark_spend_cap(spend.spend_cap_id)
        except Exception as exc:
            close_errors.append(exc)
        finally:
            close_done.set()

    with bench._benchmark_run_lock(
        spend.run_identity["run_tag"],
        tmp_path / "route.jsonl",
        spend.spend_cap_id,
        experiment_id=spend.experiment_id,
    ):
        closer = threading.Thread(target=close_cap)
        closer.start()
        assert close_started.wait(1)
        assert not close_done.wait(0.1)

    closer.join(2)
    assert close_done.is_set()
    assert not close_errors
    assert spend.store.spend_cap_state(spend.spend_cap_id)["closed"] is True


def test_legacy_run_scope_schema_is_migrated_without_losing_rows():
    base_url = "https://openrouter.ai/api/v1"
    settings = bench.pin_benchmark_provider(
        Settings(
            base_url=base_url,
            api_key="test-key",
            model="z-ai/glm-5.3-flash",
            min_confidence=0.5,
            allow_nits=False,
            routes=(Route("openrouter", base_url, ("z-ai/glm-5.3-flash",), "test-key"),),
        ),
        "provider-a",
    )
    args = {
        "experiment_id": "legacy-scope-v1",
        "experiment_budget_usd": "1.00",
        "run_tag": "legacy-scope-run-v1",
        "review_budget_usd": "0.10",
        "max_completion_tokens": 1024,
        "manifest_entries": [{
            "repo": "o/r", "number": 42,
            "base_sha": PR["base_sha"], "head_sha": PR["head_sha"],
        }],
        "settings": settings,
    }
    original = bench.BenchmarkSpend(**args)
    with sqlite3.connect(bench.DEFAULT_BENCHMARK_SPEND_DB) as conn:
        original_items = conn.execute(
            "SELECT run_tag, repo, number FROM benchmark_spend_items"
        ).fetchall()
        conn.execute("ALTER TABLE benchmark_spend_scopes DROP COLUMN scope_json")

    migrated = bench.BenchmarkSpend(**args)

    with sqlite3.connect(bench.DEFAULT_BENCHMARK_SPEND_DB) as conn:
        columns = {row[1] for row in conn.execute(
            "PRAGMA table_info(benchmark_spend_scopes)"
        )}
        row = conn.execute(
            "SELECT scope_sha256, scope_json FROM benchmark_spend_scopes "
            "WHERE run_tag = ?",
            ("legacy-scope-run-v1",),
        ).fetchone()
        assert conn.execute(
            "SELECT run_tag, repo, number FROM benchmark_spend_items"
        ).fetchall() == original_items

    assert "scope_json" in columns
    assert row == (migrated.run_scope_sha256, migrated.run_scope_json)
    assert original.run_identity == migrated.run_identity


def test_pin_benchmark_provider_accepts_the_configured_direct_openai_route():
    base_url = "https://api.openai.com/v1"
    route = Route(
        provider="openai",
        base_url=base_url,
        models=("gpt-6-luna",),
        api_key="test-key",
    )
    settings = Settings(
        base_url=base_url,
        api_key="test-key",
        model="gpt-6-luna",
        min_confidence=0.5,
        allow_nits=False,
        routes=(route,),
    )

    pinned = bench.pin_benchmark_provider(settings, "openai")

    assert pinned.routes == (route,)


def test_pin_benchmark_provider_selects_one_direct_route_model():
    base_url = "https://integrate.api.nvidia.com/v1"
    routes = (
        Route("nvidia", base_url, ("stepfun-ai/step-5-preview",), "test-key"),
        Route("nvidia", base_url, ("z-ai/glm-5.3-flash",), "test-key"),
    )
    settings = Settings(
        base_url=base_url,
        api_key="test-key",
        model="z-ai/glm-5.3-flash",
        min_confidence=0.5,
        allow_nits=False,
        routes=routes,
    )

    pinned = bench.pin_benchmark_provider(settings, "nvidia")

    assert pinned.routes == (routes[1],)
    assert pinned.model == "z-ai/glm-5.3-flash"


def test_pin_benchmark_provider_refuses_deprecated_nvidia_route():
    base_url = "https://integrate.api.nvidia.com/v1"
    route = Route("nvidia", base_url, ("moonshotai/kimi-k3",), "test-key")
    settings = Settings(
        base_url=base_url,
        api_key="test-key",
        model="moonshotai/kimi-k3",
        min_confidence=0.5,
        allow_nits=False,
        routes=(route,),
    )

    with pytest.raises(bench.providers.UnpriceableRoute, match="deprecated"):
        bench.pin_benchmark_provider(settings, "nvidia")


def test_pin_benchmark_provider_reduces_openrouter_group_to_one_model():
    base_url = "https://openrouter.ai/api/v1"
    route = Route(
        "openrouter", base_url,
        ("z-ai/glm-5.3-flash", "deepseek/deepseek-v4.1-flash-1017"),
        "test-key",
    )
    settings = Settings(
        base_url=base_url,
        api_key="test-key",
        model="deepseek/deepseek-v4.1-flash-1017",
        min_confidence=0.5,
        allow_nits=False,
        routes=(route,),
    )

    pinned = bench.pin_benchmark_provider(settings, "provider-a")

    assert pinned.routes == (
        Route(
            "openrouter", base_url,
            ("deepseek/deepseek-v4.1-flash-1017",),
            "test-key",
            ("provider-a",),
        ),
    )


def test_benchmark_spend_accepts_direct_openai_with_an_explicit_price_policy():
    base_url = "https://api.openai.com/v1"
    settings = Settings(
        base_url=base_url,
        api_key="test-key",
        model="gpt-6-luna",
        min_confidence=0.5,
        allow_nits=False,
        reasoning="medium",
        routes=(Route("openai", base_url, ("gpt-6-luna",), "test-key"),),
    )

    spend = bench.BenchmarkSpend(
        experiment_id="week35-openai-v1",
        experiment_budget_usd="39.34",
        run_tag="week35-openai-prompt-v1",
        review_budget_usd="0.10",
        max_completion_tokens=1024,
        manifest_entries=[{
            "repo": "o/r", "number": 42,
            "base_sha": PR["base_sha"], "head_sha": PR["head_sha"],
        }],
        settings=settings,
    )

    budget = spend.for_pr("o/r", 42, PR)
    budget.reserve(
        "openai-attestation-attempt",
        Decimal("0.001"),
        request_fingerprint="a" * 64,
    )
    spend.store.record_attempt_response(
        budget.job_id,
        "openai-attestation-attempt",
        {
            "generation_id": "chatcmpl-test",
            "requested_model": "gpt-6-luna",
            "requested_provider": "openai",
            "model": "gpt-6-luna",
            "provider": "openai",
            "quantization": "not-reported",
            "prompt_tokens": 100,
            "completion_tokens": 50,
            "actual_cost_usd": "0.000035",
            "price_policy_id": "openai:gpt-6-luna:standard-2026-10-19",
            "cost_basis": "conservative_uncached_usage_upper_bound",
            "attestation_valid": True,
        },
    )
    budget.settle(
        "openai-attestation-attempt",
        Decimal("0.000035"),
        details={
            "actual_cost_usd": "0.000035",
            "price_policy_id": "openai:gpt-6-luna:standard-2026-10-19",
            "cost_basis": "conservative_uncached_usage_upper_bound",
            "attestation_valid": True,
        },
    )

    assert spend.store.spend_state(budget.job_id)["limit_usd"] == "0.10"
    assert spend.store.spend_cap_state("week35-openai-v1")["limit_usd"] == "39.34"
    attestation = spend.attestation(budget)
    assert attestation["price_policy_id"] == "openai:gpt-6-luna:standard-2026-10-19"
    assert attestation["cost_basis"] == "conservative_uncached_usage_upper_bound"


def test_route_experiments_share_one_campaign_cap_without_pooling_identity():
    base_url = "https://api.openai.com/v1"
    settings = Settings(
        base_url=base_url,
        api_key="test-key",
        model="gpt-6-luna",
        min_confidence=0.5,
        allow_nits=False,
        reasoning="medium",
        routes=(Route("openai", base_url, ("gpt-6-luna",), "test-key"),),
    )
    common = {
        "experiment_budget_usd": "0.80",
        "spend_cap_id": "week4-prompt-campaign",
        "review_budget_usd": "0.50",
        "max_completion_tokens": 1024,
        "max_rpc_cost_usd": "0.50",
        "budget_manifest_sha256": "a" * 64,
        "manifest_entries": [
            {
                "repo": "o/r", "number": number,
                "base_sha": PR["base_sha"], "head_sha": PR["head_sha"],
            }
            for number in (42, 43)
        ],
        "settings": settings,
    }
    first = bench.BenchmarkSpend(
        experiment_id="week4-prompt-openai-v1",
        run_tag="week4-openai-v1",
        **common,
    )
    with pytest.raises(ValueError, match="experiment scope does not match"):
        bench.BenchmarkSpend(
            experiment_id="week4-prompt-openai-v1",
            run_tag="week4-openai-v1-different-cap",
            **{**common, "max_rpc_cost_usd": "0.49"},
        )
    with pytest.raises(ValueError, match="campaign cap budget manifest does not match"):
        bench.BenchmarkSpend(
            experiment_id="week4-prompt-kimi-v1",
            run_tag="week4-kimi-v1",
            **{**common, "budget_manifest_sha256": "b" * 64},
        )
    with pytest.raises(ValueError, match="campaign cap requires its budget manifest digest"):
        bench.BenchmarkSpend(
            experiment_id="week4-prompt-campaign",
            run_tag="week4-campaign-no-digest-v1",
            **{**common, "spend_cap_id": "week4-prompt-campaign", "budget_manifest_sha256": None},
        )
    second = bench.BenchmarkSpend(
        experiment_id="week4-prompt-nous-v1",
        run_tag="week4-nous-v1",
        **common,
    )
    first_budget = first.for_pr("o/r", 42, PR)
    second_budget = second.for_pr("o/r", 42, PR)

    assert first.run_identity != second.run_identity
    assert first_budget.max_rpc_cost_usd == Decimal("0.50")
    assert first.store.spend_cap_state("week4-prompt-campaign")["limit_usd"] == "0.80"
    assert first_budget.reserve("openai-attempt", Decimal("0.50"))
    first_attestation = first.attestation(first_budget)
    assert first_attestation["spend_cap_id"] == "week4-prompt-campaign"
    assert first_attestation["experiment_spend"]["limit_usd"] == "0.80"
    with pytest.raises(BudgetExceeded):
        second_budget.reserve("nous-over-cap", Decimal("0.31"))

    bench.close_benchmark_experiment("week4-prompt-openai-v1")
    assert first.store.spend_cap_state("week4-prompt-campaign")["closed"] is False
    assert second_budget.reserve("nous-attempt", Decimal("0.30"))
    third_pr = dict(PR, number=43)
    third_budget = second.for_pr("o/r", 43, third_pr)
    assert bench.main(["--close-spend-cap", "week4-prompt-campaign"]) == 0
    assert first.store.spend_cap_state("week4-prompt-campaign")["closed"] is True
    with pytest.raises(BudgetExceeded, match="closed"):
        third_budget.reserve("after-campaign-close", Decimal("0.01"))


def test_unbound_spend_cap_cannot_be_promoted_to_manifest_campaign():
    base_url = "https://api.openai.com/v1"
    settings = Settings(
        base_url=base_url,
        api_key="test-key",
        model="gpt-6-luna",
        min_confidence=0.5,
        allow_nits=False,
        reasoning="medium",
        routes=(Route("openai", base_url, ("gpt-6-luna",), "test-key"),),
    )
    entry = {
        "repo": "o/r",
        "number": 42,
        "base_sha": PR["base_sha"],
        "head_sha": PR["head_sha"],
    }
    legacy = bench.BenchmarkSpend(
        experiment_id="campaign-v1",
        experiment_budget_usd="300.00",
        run_tag="campaign-v1",
        review_budget_usd="0.50",
        max_completion_tokens=1024,
        manifest_entries=[entry],
        settings=settings,
    )
    budget = legacy.for_pr("o/r", 42, PR)
    assert budget.reserve("legacy-attempt", Decimal("0.25"))
    budget.settle("legacy-attempt", Decimal("0.25"), details={})

    with pytest.raises(ValueError, match="cannot bind campaign cap after an unbound experiment"):
        bench.BenchmarkSpend(
            experiment_id="route-openai-v1",
            spend_cap_id="campaign-v1",
            experiment_budget_usd="300.00",
            run_tag="route-openai-v1",
            review_budget_usd="0.50",
            max_completion_tokens=1024,
            max_rpc_cost_usd="0.50",
            budget_manifest_sha256="a" * 64,
            manifest_entries=[entry],
            settings=settings,
        )


def test_benchmark_experiment_cannot_split_one_cap_across_ledgers(
    tmp_path, monkeypatch
):
    base_url = "https://openrouter.ai/api/v1"
    settings = Settings(
        base_url=base_url,
        api_key="test-key",
        model="z-ai/glm-5.3-flash",
        min_confidence=0.5,
        allow_nits=False,
        routes=(Route(
            "explicit", base_url, ("z-ai/glm-5.3-flash",), "test-key",
            ("provider-a",),
        ),),
    )
    first_db = tmp_path / "benchmark-spend.sqlite3"
    monkeypatch.setattr(bench, "DEFAULT_BENCHMARK_SPEND_DB", first_db, raising=False)
    common = {
        "experiment_id": "week35-v1",
        "experiment_budget_usd": "40.00",
        "run_tag": "week35-prompt-v1",
        "review_budget_usd": "40.00",
        "max_completion_tokens": 1024,
        "manifest_entries": [{
            "repo": "o/r", "number": 42,
            "base_sha": PR["base_sha"], "head_sha": PR["head_sha"],
        }],
        "settings": settings,
    }
    bench.BenchmarkSpend(**common)
    assert bench.DEFAULT_BENCHMARK_SPEND_DB == first_db

    with pytest.raises(TypeError):
        bench.BenchmarkSpend(
            tmp_path / "other-benchmark-spend.sqlite3",
            **{**common, "run_tag": "week35-context-v1"},
        )
    with pytest.raises(SystemExit):
        bench.main(["--spend-db", str(tmp_path / "other-benchmark-spend.sqlite3")])


def test_benchmark_ledger_path_is_stable_across_home_overrides(tmp_path):
    project_root = Path(__file__).resolve().parents[1]
    code = (
        "from eval.benchmark import DEFAULT_BENCHMARK_SPEND_DB; "
        "print(DEFAULT_BENCHMARK_SPEND_DB.resolve())"
    )
    paths = []
    for home in (tmp_path / "home-a", tmp_path / "home-b"):
        home.mkdir()
        env = {
            "HOME": str(home),
            "PATH": os.environ["PATH"],
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=project_root,
            env=env,
            capture_output=True,
            check=True,
            text=True,
        )
        paths.append(result.stdout.strip())

    assert paths[0] == paths[1]


def test_week35_arms_share_one_durable_total_spend_cap(tmp_path):
    base_url = "https://openrouter.ai/api/v1"
    settings = Settings(
        base_url=base_url,
        api_key="test-key",
        model="z-ai/glm-5.3-flash",
        min_confidence=0.5,
        allow_nits=False,
        routes=(Route("explicit", base_url, ("z-ai/glm-5.3-flash",), "test-key",
                      ("provider-a",)),),
    )
    common = {
        "experiment_id": "week35",
        "experiment_budget_usd": "0.001",
        "review_budget_usd": "0.01",
        "max_completion_tokens": 1024,
        "manifest_entries": [{
            "repo": "o/r", "number": 42,
            "base_sha": PR["base_sha"], "head_sha": PR["head_sha"],
        }],
    }
    prompt = bench.BenchmarkSpend(
        **common, run_tag="week35-prompt-v1", settings=settings
    )
    prompt_budget = prompt.for_pr("o/r", 42, PR)
    assert prompt_budget.reserve("prompt-attempt", Decimal("0.0006"))
    prompt_budget.settle("prompt-attempt", Decimal("0.0004"), details={})

    context = bench.BenchmarkSpend(
        **common,
        run_tag="week35-context-v1",
        settings=replace(settings, repo_context=True),
    )
    context_budget = context.for_pr("o/r", 42, PR)
    assert context_budget.reserve("context-attempt", Decimal("0.0006"))
    context_budget.settle("context-attempt", Decimal("0.0006"), details={})

    with pytest.raises(BudgetExceeded, match="shared spend cap"):
        prompt_budget.reserve("prompt-over-cap", Decimal("0.0001"))
    assert prompt.store.spend_cap_state("week35") == {
        "limit_usd": "0.001",
        "charged_usd": "0.0010",
        "reserved_usd": "0",
        "blocked": True,
        "closed": False,
    }


def test_budgeted_benchmark_refuses_manifest_sha_drift_before_model_review(
    tmp_path, monkeypatch
):
    base_url = "https://openrouter.ai/api/v1"
    settings = Settings(
        base_url=base_url,
        api_key="test-key",
        model="z-ai/glm-5.3-flash",
        min_confidence=0.5,
        allow_nits=False,
        routes=(Route("explicit", base_url, ("z-ai/glm-5.3-flash",), "test-key",
                      ("provider-a",)),),
    )
    spend = bench.BenchmarkSpend(
        experiment_id="week35",
        experiment_budget_usd="1.00",
        run_tag="week35-prompt-v1",
        review_budget_usd="0.02",
        max_completion_tokens=1024,
        manifest_entries=[{
            "repo": "o/r", "number": 42,
            "base_sha": PR["base_sha"], "head_sha": PR["head_sha"],
        }],
        settings=settings,
    )
    monkeypatch.setattr(bench, "fetch_pr", lambda repo, number: {**PR, "head_sha": "d" * 40})
    monkeypatch.setattr(
        bench, "review_pr", lambda *args, **kwargs: pytest.fail("model must not be called")
    )

    with pytest.raises(ValueError, match="frozen benchmark manifest"):
        bench.process_one({"repo": "o/r", "number": 42}, settings, spend=spend)


def test_process_one_scores_and_drops_bots(tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "fetch_pr", lambda repo, number: PR)
    monkeypatch.setattr(bench, "review_pr", lambda pr, settings: [_c()])
    rec = bench.process_one({"repo": "o/r", "number": 42}, _Settings())
    assert rec["status"] == "ok"
    assert rec["metrics"]["engine_comments"] == 1
    assert rec["metrics"]["matched"] == 1          # matches the alice comment
    assert rec["metrics"]["precision"] == 1.0
    assert rec["metrics"]["recall"] == 0.5         # 1 of 2 human comments
    # the dependabot comment must not be ground truth
    assert all("bump" not in i["description"] for i in rec["gt_issues"])


def test_score_pr_zero_comment_row_is_complete_and_resumable(monkeypatch):
    """A zero-comment status=ok row must serialize numeric precision so the
    run-bound row validator (and therefore resume/merge/serving) accepts it.
    PrMetrics.precision is None in that case; the writer normalizes to 0."""
    monkeypatch.setattr(bench, "fetch_pr", lambda repo, number: PR)
    rec = bench.score_pr(PR, [], "o/r", 42, "m", 0.5, "medium")
    assert rec["status"] == "ok"
    assert rec["metrics"]["engine_comments"] == 0
    assert rec["metrics"]["precision"] == 0.0
    from eval.result_validation import is_complete_success_record

    assert is_complete_success_record(rec, verify_matcher=True)


def test_process_one_uses_budget_and_persists_serving_attestation(monkeypatch):
    token = object()

    class FakeSpend:
        run_identity = {
            "run_tag": "test-run",
            "scope_sha256": "e" * 64,
            "repo_context": False,
            "ledger_id": bench.benchmark_spend_ledger_id(),
        }

        def for_pr(self, repo, number, pr):
            assert (repo, number, pr["head_sha"]) == ("o/r", 42, PR["head_sha"])
            return token

        def attestation(self, budget):
            assert budget is token
            return {
                "served_model": "z-ai/glm-5.3-flash",
                "provider": "provider-a",
                "quantization": "fp8",
                "attestation_valid": True,
                "spend_ledger_id": bench.benchmark_spend_ledger_id(),
            }

    def fake_review(pr, settings, *, budget=None):
        assert budget is token
        return [_c()]

    monkeypatch.setattr(bench, "fetch_pr", lambda repo, number: PR)
    monkeypatch.setattr(bench, "review_pr", fake_review)

    rec = bench.process_one({"repo": "o/r", "number": 42}, _Settings(), spend=FakeSpend())

    assert rec["benchmark_run"]["run_tag"] == "test-run"
    assert rec["spend_attestation"]["provider"] == "provider-a"
    assert rec["spend_attestation"]["quantization"] == "fp8"
    assert rec["spend_attestation"]["attestation_valid"] is True


def test_score_pr_measures_only_comments_delivery_can_place(tmp_path):
    comments = [
        _c(line=11, title="lock dropped before read"),
        _c(line=10, title="unpostable context-line comment"),
    ]

    rec = bench.score_pr(PR, comments, "o/r", 42, "test-model", 0.7, None)

    assert rec["metrics"]["engine_comments"] == 1
    assert rec["metrics"]["matched"] == 1


def test_score_pr_persists_ground_truth_line_anchor(monkeypatch):
    issue = GroundTruthIssue(
        pr=42,
        id="lc-issue-1",
        title="Correct line anchor",
        description="This ground-truth issue has a source line anchor",
        severity="medium",
        candidate_files={"src/a.py"},
        line=37,
    )
    monkeypatch.setattr(bench.gt_review, "all_issues", lambda _pr: [issue])

    record = bench.score_pr(
        {"base_sha": PR["base_sha"], "head_sha": PR["head_sha"], "files": []},
        [],
        "o/r",
        42,
        "test-model",
        0.5,
        "medium",
    )

    assert record["gt_issues"][0]["line"] == 37


def test_score_pr_refuses_missing_source_refs():
    pr = {
        key: value for key, value in PR.items() if key not in {"base_sha", "head_sha"}
    }
    with pytest.raises(ValueError, match="both PR base and head SHAs"):
        bench.score_pr(pr, [_c()], "o/r", 42, "test-model", 0.7, None)


@pytest.mark.parametrize("missing_ref", ["base_sha", "head_sha"])
def test_process_one_rejects_missing_source_ref_before_model_review(
    missing_ref, monkeypatch
):
    pr = dict(PR)
    pr.pop(missing_ref)
    review_calls = []
    monkeypatch.setattr(bench, "fetch_pr", lambda repo, number: pr)
    monkeypatch.setattr(
        bench,
        "review_pr",
        lambda pr, settings: review_calls.append(1) or [_c()],
    )

    with pytest.raises(ValueError, match="both PR base and head SHAs"):
        bench.process_one(
            {"repo": "o/r", "number": 42}, _Settings()  # type: ignore[arg-type]
        )

    assert review_calls == []


def test_process_one_records_context_coverage(tmp_path, monkeypatch):
    calls = []
    context_outcomes = [
        {"path": "src/a.py", "status": "retrieved"},
        {"path": "src/b.py", "status": "not_retrieved", "reason": "http_404"},
        {"path": "src/c.py", "status": "not_attempted", "reason": "no_hunks"},
    ]
    pr = dict(
        PR,
        repo_context_requested=3,
        repo_context_retrieved=1,
        repo_context_outcomes=context_outcomes,
        base_sha="base123",
        head_sha="abc123",
    )

    def fake_fetch(repo, number, *, include_context=False):
        calls.append(include_context)
        return pr

    settings = _Settings()
    settings.repo_context = True
    monkeypatch.setattr(bench, "fetch_pr", fake_fetch)
    monkeypatch.setattr(bench, "review_pr", lambda pr, settings: [_c()])
    rec = bench.process_one({"repo": "o/r", "number": 42}, settings)  # type: ignore[arg-type]
    assert calls == [True]
    assert rec["repo_context_requested"] == 3
    assert rec["repo_context_retrieved"] == 1
    assert rec["repo_context_outcomes"] == context_outcomes
    assert (rec["repo_base_sha"], rec["repo_head_sha"]) == ("base123", "abc123")


def test_process_one_no_ground_truth(tmp_path, monkeypatch):
    pr = dict(PR, line_comments=[], reviews=[])
    monkeypatch.setattr(bench, "fetch_pr", lambda repo, number: pr)
    monkeypatch.setattr(bench, "review_pr", lambda pr, settings: [_c()])
    rec = bench.process_one({"repo": "o/r", "number": 42}, _Settings())
    assert rec["status"] == "no-ground-truth"


def test_run_scope_legacy_backfill_cannot_rebind_run_tag_to_another_experiment():
    entry = {
        "repo": "o/r", "number": 42,
        "base_sha": PR["base_sha"], "head_sha": PR["head_sha"],
    }
    settings = _openrouter_test_settings()
    original_args = {
        "experiment_id": "route-original-v1",
        "spend_cap_id": "campaign-scope-rebind-v1",
        "experiment_budget_usd": "300.00",
        "run_tag": "shared-run-tag-v1",
        "review_budget_usd": "0.50",
        "max_completion_tokens": 1024,
        "max_rpc_cost_usd": "0.50",
        "budget_manifest_sha256": "a" * 64,
        "manifest_entries": [entry],
        "settings": settings,
    }
    original = bench.BenchmarkSpend(**original_args)
    budget = original.for_pr("o/r", 42, PR)
    budget.reserve("old-settled-attempt", Decimal("0.001"))
    budget.settle(
        "old-settled-attempt",
        Decimal("0.0001"),
        details={
            "requested_model": settings.model,
            "model": settings.model,
            "provider": "provider-a",
            "quantization": "fp8",
            "actual_cost_usd": "0.0001",
            "attestation_valid": True,
        },
    )
    legacy_scope = json.loads(original.run_scope_json)
    legacy_scope.pop("experiment_id")
    legacy_hash = hashlib.sha256(
        json.dumps(legacy_scope, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    with sqlite3.connect(bench.DEFAULT_BENCHMARK_SPEND_DB) as conn:
        conn.execute(
            "UPDATE benchmark_spend_scopes SET scope_sha256 = ?, scope_json = NULL "
            "WHERE run_tag = ?",
            (legacy_hash, original_args["run_tag"]),
        )

    with pytest.raises(ValueError, match="does not match this run tag"):
        bench.BenchmarkSpend(**{**original_args, "experiment_id": "route-other-v1"})

    with sqlite3.connect(bench.DEFAULT_BENCHMARK_SPEND_DB) as conn:
        scope_row = conn.execute(
            "SELECT scope_sha256, scope_json FROM benchmark_spend_scopes "
            "WHERE run_tag = ?",
            (original_args["run_tag"],),
        ).fetchone()
        experiment_rows = conn.execute(
            "SELECT experiment_id FROM benchmark_spend_experiments ORDER BY experiment_id"
        ).fetchall()
    assert scope_row == (legacy_hash, None)
    assert experiment_rows == [("route-original-v1",)]
    assert original.store.spend_attempts(budget.job_id)[0]["state"] == "settled"


def test_write_jsonl_atomic_refuses_dangling_symlink(tmp_path):
    destination = tmp_path / "results.jsonl"
    target = tmp_path / "missing-target.jsonl"
    destination.symlink_to(target)

    with pytest.raises(FileExistsError, match="symlink"):
        bench._write_jsonl_atomic(destination, [{"repo": "o/r", "number": 1}])

    assert destination.is_symlink()
    assert not target.exists()


def test_run_refuses_dangling_symlink_output_before_preflight(tmp_path, monkeypatch):
    manifest = tmp_path / "manifest.jsonl"
    manifest.write_text(json.dumps({
        "repo": "o/r", "number": 1,
        "base_sha": PR["base_sha"], "head_sha": PR["head_sha"],
    }) + "\n")
    output = tmp_path / "results.jsonl"
    target = tmp_path / "missing-target.jsonl"
    output.symlink_to(target)
    monkeypatch.setattr(
        bench.Settings,
        "from_env",
        lambda: pytest.fail("settings must not load before output-path validation"),
    )
    monkeypatch.setattr(
        bench,
        "fetch_pr_refs",
        lambda *_: pytest.fail("source refs must not be fetched for a symlink output"),
    )

    with pytest.raises(ValueError, match="output path.*symlink"):
        bench.run(
            str(manifest),
            str(output),
            workers=1,
            limit=None,
            experiment_id="route-openai-v1",
            spend_cap_id="week4-campaign-v1",
            experiment_budget_usd="300.00",
            run_tag="symlink-output-v1",
            review_budget_usd="0.50",
            max_completion_tokens=1024,
            max_rpc_cost_usd="0.50",
            expected_budget_manifest_sha256=hashlib.sha256(
                manifest.read_bytes()
            ).hexdigest(),
            provider_only="openai",
        )

    assert output.is_symlink()
    assert not target.exists()


def _valid_ok_resume_record():
    return {
        "repo": "o/r",
        "number": 1,
        "status": "ok",
        "repo_base_sha": PR["base_sha"],
        "repo_head_sha": PR["head_sha"],
        "engine_comments": [],
        "matched": [],
        "gt_issues": [{
            "id": "issue-1",
            "kind": "body",
            "line": None,
            "severity": "high",
            "title": "A real issue",
            "description": "A verified finding",
            "files": [],
            "matched": False,
        }],
        "metrics": {
            "engine_comments": 0,
            "matched": 0,
            "nits": 0,
            "gt_issues": 1,
            "matched_gt": 0,
            "precision": 0.0,
            "recall": 0.0,
        },
        "spend_attestation": {
            "attestation_valid": True,
            "job_id": "job",
            "attempt_id": "attempt",
            "experiment_id": "experiment",
            "spend_cap_id": "campaign",
            "spend_ledger_id": "b" * 64,
            "requested_model": "model",
            "served_model": "model",
            "provider": "provider",
            "quantization": "fp16",
            "attempt_state": "settled",
            "limit_usd": "1.00",
            "charged_usd": "0.0001",
            "reserved_usd": "0",
            "attempt_reserved_usd": "0.001",
            "attempt_charged_usd": "0.0001",
            "experiment_spend": {
                "limit_usd": "300.00",
                "charged_usd": "0.0001",
                "reserved_usd": "0",
                "blocked": False,
                "closed": False,
            },
            "price_policy_id": "offline",
            "cost_basis": "offline",
            "prompt_tokens": 1,
            "completion_tokens": 1,
        },
    }


def test_pin_manifest_rejects_dangling_symlink_before_fetch(tmp_path, monkeypatch):
    manifest = tmp_path / "manifest.jsonl"
    manifest.write_text(json.dumps({"repo": "o/r", "number": 1}) + "\n")
    output = tmp_path / "pinned.jsonl"
    target = tmp_path / "missing-pinned-target.jsonl"
    output.symlink_to(target)
    fetches = []
    monkeypatch.setattr(
        bench,
        "fetch_pr",
        lambda *_: fetches.append(True) or {"base_sha": "b" * 40, "head_sha": "c" * 40},
    )

    with pytest.raises(FileExistsError, match="symlink"):
        bench.pin_manifest(manifest, output)

    assert fetches == []
    assert output.is_symlink()
    assert not target.exists()


def test_run_refuses_symlink_inserted_after_initial_path_check(tmp_path, monkeypatch):
    manifest = tmp_path / "manifest.jsonl"
    manifest.write_text(json.dumps({
        "repo": "o/r", "number": 1,
        "base_sha": PR["base_sha"], "head_sha": PR["head_sha"],
    }) + "\n")
    output = tmp_path / "results.jsonl"
    target = tmp_path / "missing-target.jsonl"
    original_spend = bench.BenchmarkSpend

    def register_spend_then_replace_output(*args, **kwargs):
        spend = original_spend(*args, **kwargs)
        output.symlink_to(target)
        return spend

    monkeypatch.setattr(bench.Settings, "from_env", _openrouter_test_settings)
    monkeypatch.setattr(bench, "BenchmarkSpend", register_spend_then_replace_output)
    monkeypatch.setattr(
        bench,
        "process_one",
        lambda *_args, **_kwargs: pytest.fail("a symlink output must fail before processing"),
    )

    with pytest.raises(ValueError, match="symlink"):
        bench.run(
            str(manifest),
            str(output),
            workers=1,
            limit=None,
            experiment_id="race-output-v1",
            experiment_budget_usd="1.00",
            run_tag="race-output-v1",
            review_budget_usd="0.50",
            max_completion_tokens=1024,
            provider_only="provider-a",
        )

    assert output.is_symlink()
    assert not target.exists()


def test_load_done_open_is_nofollow_across_symlink_race(tmp_path, monkeypatch):
    output = tmp_path / "results.jsonl"
    target = tmp_path / "missing-target.jsonl"
    real_open = os.open
    injected = False

    def inject_symlink_before_open(path, flags, *args, **kwargs):
        nonlocal injected
        if Path(path) == output and not injected:
            injected = True
            output.symlink_to(target)
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(bench.os, "open", inject_symlink_before_open)

    with pytest.raises(ValueError, match="symlink"):
        bench.load_done(output)

    assert injected
    assert output.is_symlink()
    assert not target.exists()


def test_load_done_rejects_torn_jsonl_tail_before_resume(tmp_path):
    path = tmp_path / "partial.jsonl"
    path.write_text(json.dumps(_valid_ok_resume_record()) + "\n{\"repo\":\"o/r\",\"number\":")
    original = path.read_bytes()

    with pytest.raises(ValueError, match="invalid JSONL at line 2"):
        bench.load_done(path)

    assert path.read_bytes() == original


def test_load_done_rejects_parseable_but_incomplete_result_record(tmp_path):
    path = tmp_path / "partial.jsonl"
    path.write_text(json.dumps({"repo": "o/r", "number": 1}))
    original = path.read_bytes()

    with pytest.raises(ValueError, match="invalid result record at line 1"):
        bench.load_done(path)

    assert path.read_bytes() == original


def test_load_done_rejects_success_without_required_result_fields(tmp_path):
    path = tmp_path / "partial-ok.jsonl"
    expected_run = {
        "run_tag": "test-run",
        "scope_sha256": "a" * 64,
        "repo_context": False,
        "ledger_id": "b" * 64,
    }
    complete = _valid_ok_resume_record()
    complete["benchmark_run"] = expected_run
    malformed_records = [
        {**complete, "metrics": {}},
        {
            **complete,
            "spend_attestation": {
                "attestation_valid": True,
                "job_id": "job",
                "attempt_id": "attempt",
                "attempt_state": "settled",
                "served_model": "model",
                "provider": "provider",
                "quantization": "fp16",
            },
        },
    ]
    for record in malformed_records:
        path.write_text(json.dumps(record) + "\n")
        original = path.read_bytes()

        with pytest.raises(ValueError, match="incomplete status=ok result at line 1"):
            bench.load_done(path, expected_run=expected_run)

        assert path.read_bytes() == original


def test_load_done_rejects_status_ok_without_ground_truth_issues(tmp_path):
    path = tmp_path / "empty-gt-ok.jsonl"
    record = _valid_ok_resume_record()
    record["gt_issues"] = []
    record["metrics"]["gt_issues"] = 0
    path.write_text(json.dumps(record) + "\n")
    original = path.read_bytes()

    with pytest.raises(ValueError, match="incomplete status=ok result at line 1"):
        bench.load_done(path)

    assert path.read_bytes() == original


def test_load_done_rejects_metrics_not_derived_from_result_lists(tmp_path):
    path = tmp_path / "inconsistent-metrics.jsonl"
    record = _valid_ok_resume_record()
    record["gt_issues"] = [{
        "id": "issue-1",
        "kind": "body",
        "line": None,
        "severity": "high",
        "title": "A real issue",
        "description": "A verified finding",
        "files": [],
        "matched": False,
    }]
    record["metrics"]["gt_issues"] = 1
    record["metrics"]["matched_gt"] = 1
    record["metrics"]["recall"] = 1.0
    path.write_text(json.dumps(record) + "\n")
    original = path.read_bytes()

    with pytest.raises(ValueError, match="incomplete status=ok result at line 1"):
        bench.load_done(path)

    assert path.read_bytes() == original


def test_load_done_rejects_incomplete_scored_list_entries(tmp_path):
    path = tmp_path / "incomplete-list-entry.jsonl"
    base = _valid_ok_resume_record()
    invalid_records = [
        {
            **base,
            "gt_issues": [{"id": "issue-1", "files": [], "matched": False}],
            "metrics": {**base["metrics"], "gt_issues": 1},
        },
        {
            **base,
            "engine_comments": [{"severity": "high"}],
            "metrics": {**base["metrics"], "engine_comments": 1},
        },
    ]

    for record in invalid_records:
        path.write_text(json.dumps(record) + "\n")
        original = path.read_bytes()

        with pytest.raises(ValueError, match="incomplete status=ok result at line 1"):
            bench.load_done(path)

        assert path.read_bytes() == original


def test_load_done_rejects_many_to_one_matched_issue_rows(tmp_path):
    path = tmp_path / "many-to-one-match.jsonl"
    record = _valid_ok_resume_record()
    first_comment = {
        "path": "src/a.py", "line": 10, "severity": "major",
        "category": "correctness", "title": "Issue A", "body": "Comment A",
        "confidence": 0.9,
    }
    second_comment = {
        "path": "src/b.py", "line": 20, "severity": "major",
        "category": "correctness", "title": "Issue B", "body": "Comment B",
        "confidence": 0.8,
    }
    record["engine_comments"] = [first_comment, second_comment]
    record["matched"] = [
        {"comment": first_comment, "issue_id": "issue-1"},
        {"comment": second_comment, "issue_id": "issue-1"},
    ]
    record["gt_issues"].append({
        "id": "issue-2", "kind": "body", "line": None, "severity": "high",
        "title": "Another issue", "description": "A second finding",
        "files": [], "matched": False,
    })
    record["gt_issues"][0]["matched"] = True
    record["metrics"].update({
        "engine_comments": 2,
        "matched": 2,
        "gt_issues": 2,
        "matched_gt": 1,
        "precision": 1.0,
        "recall": 0.5,
    })
    path.write_text(json.dumps(record) + "\n")
    original = path.read_bytes()

    with pytest.raises(ValueError, match="incomplete status=ok result at line 1"):
        bench.load_done(path)

    assert path.read_bytes() == original


def test_load_done_rejects_non_greedy_match_assignment(tmp_path):
    path = tmp_path / "wrong-matches.jsonl"
    record = _valid_ok_resume_record()
    high_confidence = {
        "path": "a.py", "line": 10, "severity": "major",
        "category": "correctness", "title": "cache lease expires",
        "body": "cache lease expires causing lock starvation", "confidence": 0.9,
    }
    lower_confidence = {
        "path": "a.py", "line": 20, "severity": "major",
        "category": "correctness", "title": "pool release connection",
        "body": "pool release connection leaks", "confidence": 0.8,
    }
    record["engine_comments"] = [high_confidence, lower_confidence]
    record["gt_issues"] = [
        {
            "id": "issue-a", "kind": "body", "line": None, "severity": "high",
            "title": "cache lease pool release",
            "description": "cache lease expires before pool release connection",
            "files": ["a.py"], "matched": True,
        },
        {
            "id": "issue-b", "kind": "body", "line": None, "severity": "high",
            "title": "cache lease lock starvation",
            "description": "cache lease expires before lock starvation",
            "files": ["a.py"], "matched": True,
        },
    ]
    record["matched"] = [
        {"comment": high_confidence, "issue_id": "issue-b"},
        {"comment": lower_confidence, "issue_id": "issue-a"},
    ]
    record["metrics"].update({
        "engine_comments": 2, "matched": 2, "gt_issues": 2,
        "matched_gt": 2, "precision": 1.0, "recall": 1.0,
    })
    path.write_text(json.dumps(record) + "\n")

    with pytest.raises(ValueError, match="incomplete status=ok result at line 1"):
        bench.load_done(path)


def test_merge_results_rejects_incomplete_success_row(tmp_path):
    manifest = tmp_path / "manifest.jsonl"
    manifest.write_text(json.dumps({
        "repo": "o/r", "number": 1,
        "base_sha": PR["base_sha"], "head_sha": PR["head_sha"],
    }) + "\n")
    raw = tmp_path / "raw.jsonl"
    record = _valid_ok_resume_record()
    record["benchmark_run"] = {
        "run_tag": "merge-v1", "scope_sha256": "a" * 64,
        "repo_context": False, "ledger_id": "b" * 64,
    }
    record["gt_issues"] = []
    record["metrics"]["gt_issues"] = 0
    raw.write_text(json.dumps(record) + "\n")
    merged = tmp_path / "merged.jsonl"

    with pytest.raises(ValueError, match="incomplete status=ok"):
        bench.merge_results(manifest, [raw], merged)

    assert not merged.exists()


def test_run_resumes_and_isolates_errors(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)  # isolate from the project .env
    for var in ("REVIEW_MODEL", "REVIEW_BASE_URL", "REVIEW_API_KEY",
                "NOUS_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("REVIEW_BASE_URL", "https://openrouter.ai/api/v1")
    monkeypatch.setenv("REVIEW_MODEL", "z-ai/glm-5.3-flash")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    manifest = tmp_path / "manifest.jsonl"
    manifest.write_text("\n".join(json.dumps(e) for e in [
        {"repo": "o/r", "number": number,
         "base_sha": PR["base_sha"], "head_sha": PR["head_sha"]}
        for number in (1, 2, 3)]) + "\n")
    out = tmp_path / "results.jsonl"
    # PR 1 is already done under the exact same durable run scope.
    resume_settings = bench.pin_benchmark_provider(
        Settings.from_env(), "test-provider"
    )
    resume_manifest = bench.load_manifest(manifest)
    resume_spend = bench.BenchmarkSpend(
        experiment_id="week35-test",
        experiment_budget_usd="1.00",
        run_tag="test-resume",
        review_budget_usd="0.02",
        max_completion_tokens=100,
        manifest_entries=resume_manifest,
        settings=resume_settings,
    )
    prior_budget = resume_spend.for_pr("o/r", 1, dict(PR, number=1))
    prior_attempt_id = "resume-existing-attempt"
    prior_fingerprint = "c" * 64
    prior_budget.reserve(
        prior_attempt_id,
        Decimal("0.001"),
        request_fingerprint=prior_fingerprint,
    )
    prior_budget.settle(
        prior_attempt_id,
        Decimal("0.0001"),
        details={
            "request_fingerprint": prior_fingerprint,
            "requested_model": resume_settings.model,
            "requested_provider": "test-provider",
            "model": resume_settings.model,
            "provider": "test-provider",
            "quantization": "fp8",
            "price_policy_id": resume_spend.price_policy_id,
            "cost_basis": "offline_test_usage",
            "prompt_tokens": 1,
            "completion_tokens": 1,
            "actual_cost_usd": "0.0001",
            "attestation_valid": True,
        },
    )
    out.write_text(json.dumps({
        "repo": "o/r",
        "number": 1,
        "status": "ok",
        "repo_base_sha": PR["base_sha"],
        "repo_head_sha": PR["head_sha"],
        "engine_comments": [],
        "matched": [],
        "gt_issues": [{
            "id": "resume-issue",
            "kind": "body",
            "line": None,
            "severity": "high",
            "title": "A real issue",
            "description": "A verified finding",
            "files": [],
            "matched": False,
        }],
        "metrics": {
            "engine_comments": 0, "matched": 0, "nits": 0,
            "gt_issues": 1, "matched_gt": 0, "precision": 0.0, "recall": 0.0,
        },
        "benchmark_run": resume_spend.run_identity,
        "spend_attestation": resume_spend.attestation(prior_budget),
    }))

    def fake_fetch(repo, number):
        if number == 3:
            raise RuntimeError("gh exploded")
        return dict(PR, number=number)

    monkeypatch.setattr(bench, "fetch_pr", fake_fetch)
    monkeypatch.setattr(
        bench, "review_pr", lambda pr, settings, *, budget=None: [_c()]
    )
    rc = bench.run(
        str(manifest), str(out), workers=1, limit=None,
        experiment_id="week35-test",
        experiment_budget_usd="1.00", run_tag="test-resume",
        review_budget_usd="0.02", max_completion_tokens=100,
        provider_only="test-provider",
    )
    assert rc == 0
    recs = [json.loads(line) for line in out.read_text().splitlines()]
    numbers = [r["number"] for r in recs]
    assert numbers == [1, 2, 3]                    # 1 kept, 2 scored, 3 error
    assert recs[1]["status"] == "ok"
    assert recs[2]["status"] == "error"
    assert "gh exploded" in recs[2]["error"]
    assert "1 done, 2 to do" in capsys.readouterr().out


def test_run_stops_and_cancels_queued_prs_on_provider_budget_exhaustion(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.chdir(tmp_path)
    manifest = tmp_path / "manifest.jsonl"
    manifest.write_text(
        "\n".join(
            json.dumps({
                "repo": "o/r",
                "number": number,
                "base_sha": PR["base_sha"],
                "head_sha": PR["head_sha"],
            })
            for number in (1, 2, 3)
        )
        + "\n"
    )
    out = tmp_path / "partial.jsonl"
    settings = Settings(
        base_url="https://api.openai.com/v1",
        api_key="test-key",
        model="gpt-6-luna",
        min_confidence=0.5,
        allow_nits=False,
        reasoning="medium",
        routes=(Route("openai", "https://api.openai.com/v1", ("gpt-6-luna",), "test-key"),),
    )

    class FakeSpend:
        def __init__(self, **kwargs):
            self.experiment_id = kwargs["experiment_id"]
            self.spend_cap_id = kwargs.get("spend_cap_id") or self.experiment_id
            self.run_identity = {"run_tag": "stop-402", "scope_sha256": "a" * 64,
                                "repo_context": False, "ledger_id": "b" * 64}
            self.review_budget_usd = Decimal("0.50")
            self.max_rpc_cost_usd = Decimal("0.50")
            self.total_ceiling_usd = Decimal("300.00")

    calls = []

    def fail_on_provider_exhaustion(entry, _settings, *, spend):
        calls.append(entry["number"])
        raise SpendAttemptUnsettled(
            "budgeted request failed; status=402; reservation retained",
            recoverable=False,
            status_code=402,
        )

    monkeypatch.setattr(bench.Settings, "from_env", lambda *_: settings)
    monkeypatch.setattr(bench, "pin_benchmark_provider", lambda selected, _provider: selected)
    monkeypatch.setattr(bench, "BenchmarkSpend", FakeSpend)
    monkeypatch.setattr(bench, "process_one", fail_on_provider_exhaustion)
    monkeypatch.setattr(
        bench, "fetch_pr_refs", lambda *_args: (PR["base_sha"], PR["head_sha"])
    )

    result = bench.run(
        str(manifest),
        str(out),
        workers=1,
        limit=None,
        experiment_id="w4-openai-v1",
        spend_cap_id="w4-campaign-v1",
        experiment_budget_usd="300.00",
        run_tag="stop-402",
        review_budget_usd="0.50",
        max_completion_tokens=1024,
        max_rpc_cost_usd="0.50",
        expected_budget_manifest_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest(),
        provider_only="openai",
    )

    assert result == 2
    assert calls == [1]
    rows = [json.loads(line) for line in out.read_text().splitlines()]
    assert [(row["number"], row["status"]) for row in rows] == [(1, "error")]
    assert "BUDGET_STOP=provider_http_402" in capsys.readouterr().out


def test_run_serializes_concurrent_invocations_for_one_run_tag(tmp_path, monkeypatch):
    manifest = tmp_path / "manifest.jsonl"
    entry = {
        "repo": "o/r", "number": 42,
        "base_sha": PR["base_sha"], "head_sha": PR["head_sha"],
    }
    manifest.write_text(json.dumps(entry) + "\n")
    expected_manifest_sha256 = hashlib.sha256(manifest.read_bytes()).hexdigest()
    output = tmp_path / "concurrent.jsonl"
    base_url = "https://api.openai.com/v1"
    settings = Settings(
        base_url=base_url,
        api_key="test-key",
        model="gpt-6-luna",
        min_confidence=0.5,
        allow_nits=False,
        reasoning="medium",
        routes=(Route("openai", base_url, ("gpt-6-luna",), "test-key"),),
    )
    monkeypatch.setattr(bench.Settings, "from_env", lambda: settings)
    monkeypatch.setattr(bench, "pin_benchmark_provider", lambda selected, _provider: selected)
    monkeypatch.setattr(
        bench, "fetch_pr_refs", lambda *_: (PR["base_sha"], PR["head_sha"])
    )

    first_entered = threading.Event()
    release_first = threading.Event()
    second_process_started = threading.Event()
    second_spend_created = threading.Event()
    calls = []
    failures = []
    results = {}
    calls_lock = threading.Lock()
    real_spend_class = bench.BenchmarkSpend

    def observed_spend(**kwargs):
        spend = real_spend_class(**kwargs)
        if threading.current_thread().name == "run-two":
            second_spend_created.set()
        return spend

    def fake_process_one(pr, _settings, *, spend):
        name = threading.current_thread().name
        with calls_lock:
            calls.append(name)
        budget = spend.for_pr(pr["repo"], pr["number"], pr)
        attempt_id = "concurrent-run-attempt"
        fingerprint = "c" * 64
        budget.reserve(
            attempt_id, Decimal("0.0001"), request_fingerprint=fingerprint
        )
        budget.settle(
            attempt_id,
            Decimal("0.00005"),
            details={
                "request_fingerprint": fingerprint,
                "requested_model": _settings.model,
                "requested_provider": "openai",
                "model": _settings.model,
                "provider": "openai",
                "quantization": "fp16",
                "price_policy_id": spend.price_policy_id,
                "cost_basis": "offline_test_usage",
                "prompt_tokens": 1,
                "completion_tokens": 1,
                "actual_cost_usd": "0.00005",
                "attestation_valid": True,
            },
        )
        if name == "run-one":
            first_entered.set()
            if not release_first.wait(5):
                raise TimeoutError("first benchmark invocation was not released")
        else:
            second_process_started.set()
        return {
            "repo": pr["repo"],
            "number": pr["number"],
            "status": "ok",
            "repo_base_sha": pr["base_sha"],
            "repo_head_sha": pr["head_sha"],
            "engine_comments": [],
            "matched": [],
            "gt_issues": [{
                "id": "concurrent-issue",
                "kind": "body",
                "line": None,
                "severity": "high",
                "title": "A real issue",
                "description": "A verified finding",
                "files": [],
                "matched": False,
            }],
            "metrics": {
                "engine_comments": 0,
                "matched": 0,
                "nits": 0,
                "gt_issues": 1,
                "matched_gt": 0,
                "precision": 0.0,
                "recall": 0.0,
            },
            "benchmark_run": spend.run_identity,
            "spend_attestation": spend.attestation(budget),
        }

    monkeypatch.setattr(bench, "BenchmarkSpend", observed_spend)
    monkeypatch.setattr(bench, "process_one", fake_process_one)

    def invoke_run(name):
        try:
            results[name] = bench.run(
                str(manifest),
                str(output),
                workers=1,
                limit=None,
                experiment_id="route-openai-v1",
                spend_cap_id="week4-campaign-v1",
                experiment_budget_usd="300.00",
                run_tag="week4-openai-v1",
                review_budget_usd="0.50",
                max_completion_tokens=1024,
                max_rpc_cost_usd="0.50",
                expected_budget_manifest_sha256=expected_manifest_sha256,
                provider_only="openai",
            )
        except Exception as exc:  # captured for assertion in the parent thread
            failures.append(exc)

    first_thread = threading.Thread(target=invoke_run, args=("first",), name="run-one")
    second_thread = threading.Thread(target=invoke_run, args=("second",), name="run-two")
    first_thread.start()
    try:
        assert first_entered.wait(5)
        second_thread.start()
        assert second_spend_created.wait(5)
        assert not second_process_started.wait(0.2), (
            "same run tag entered processing before the first invocation finished"
        )
    finally:
        release_first.set()
        first_thread.join(5)
        if second_thread.ident is not None:
            second_thread.join(5)

    assert not first_thread.is_alive()
    assert not second_thread.is_alive()
    assert not failures
    assert results == {"first": 0, "second": 0}
    assert calls == ["run-one"]
    rows = [json.loads(line) for line in output.read_text().splitlines() if line.strip()]
    assert len(rows) == 1 and rows[0]["status"] == "ok"


def test_run_lock_serializes_distinct_routes_on_shared_campaign(tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "DEFAULT_BENCHMARK_SPEND_DB", tmp_path / "spend.sqlite3")
    first_entered = threading.Event()
    release_first = threading.Event()
    second_attempting = threading.Event()
    second_entered = threading.Event()

    def hold_first_route():
        with bench._benchmark_run_lock("route-one-v1", tmp_path / "one.jsonl", "campaign-v1"):
            first_entered.set()
            assert release_first.wait(5)

    def start_second_route():
        second_attempting.set()
        with bench._benchmark_run_lock("route-two-v1", tmp_path / "two.jsonl", "campaign-v1"):
            second_entered.set()

    first = threading.Thread(target=hold_first_route)
    second = threading.Thread(target=start_second_route)
    first.start()
    try:
        assert first_entered.wait(5)
        second.start()
        assert second_attempting.wait(5)
        assert not second_entered.wait(0.2), "route two entered while route one held the campaign lock"
    finally:
        release_first.set()
        first.join(5)
        if second.ident is not None:
            second.join(5)
    assert not first.is_alive()
    assert not second.is_alive()
    assert second_entered.is_set()


def test_cli_passes_shared_spend_cap_id_to_run(monkeypatch):
    received = {}

    def fake_run(*args, **kwargs):
        received.update(kwargs)
        return 0

    monkeypatch.setattr(bench, "run", fake_run)

    assert bench.main(
        [
            "--manifest", "pinned.jsonl",
            "--experiment-id", "route-openai-v1",
            "--spend-cap-id", "week4-campaign-v1",
            "--experiment-budget-usd", "300.00",
            "--run-tag", "route-openai-v1",
            "--max-review-cost-usd", "0.50",
            "--max-rpc-cost-usd", "0.50",
            "--expected-budget-manifest-sha256", "a" * 64,
            "--max-completion-tokens", "1024",
            "--provider-only", "openai",
        ]
    ) == 0
    assert received["experiment_id"] == "route-openai-v1"
    assert received["spend_cap_id"] == "week4-campaign-v1"
    assert received["max_rpc_cost_usd"] == "0.50"
    assert received["expected_budget_manifest_sha256"] == "a" * 64


def test_shared_campaign_runs_require_one_worker():
    with pytest.raises(ValueError, match="shared campaign-cap route runs require workers=1"):
        bench.run(
            "missing-manifest.jsonl",
            "partial.jsonl",
            workers=2,
            limit=None,
            experiment_id="route-openai-v1",
            spend_cap_id="week4-campaign-v1",
            experiment_budget_usd="300.00",
            run_tag="route-openai-v1",
            review_budget_usd="0.50",
            max_completion_tokens=1024,
            max_rpc_cost_usd="0.50",
            provider_only="openai",
        )


def test_shared_campaign_runs_require_a_per_rpc_cost_cap():
    with pytest.raises(ValueError, match="shared campaign-cap route runs require max_rpc_cost_usd"):
        bench.run(
            "missing-manifest.jsonl",
            "partial.jsonl",
            workers=1,
            limit=None,
            experiment_id="route-openai-v1",
            spend_cap_id="week4-campaign-v1",
            experiment_budget_usd="300.00",
            run_tag="route-openai-v1",
            review_budget_usd="300.00",
            max_completion_tokens=1024,
            provider_only="openai",
        )


def test_source_ref_preflight_requires_every_exact_head_and_base(monkeypatch):
    entries = [
        {"repo": "o/r", "number": 42, "base_sha": "b" * 40, "head_sha": "a" * 40},
        {"repo": "o/s", "number": 43, "base_sha": "c" * 40, "head_sha": "d" * 40},
    ]
    refs = {("o/r", 42): ("b" * 40, "a" * 40), ("o/s", 43): ("c" * 40, "d" * 40)}
    calls = []

    def fetch(repo, number):
        calls.append((repo, number))
        return refs[(repo, number)]

    monkeypatch.setattr(bench, "fetch_pr_refs", fetch)

    assert bench.validate_current_refs(entries, workers=2) == 2
    assert set(calls) == set(refs)


def test_source_ref_preflight_fails_closed_without_echoing_provider_errors(monkeypatch):
    entries = [{"repo": "o/r", "number": 42, "base_sha": "b" * 40, "head_sha": "a" * 40}]

    def fail_fetch(*args):
        raise RuntimeError("authorization token=do-not-print")

    monkeypatch.setattr(bench, "fetch_pr_refs", fail_fetch)

    with pytest.raises(RuntimeError, match="source ref preflight failed") as exc_info:
        bench.validate_current_refs(entries, workers=1)
    assert "do-not-print" not in str(exc_info.value)


def test_manifest_snapshot_parses_the_bytes_it_hashes(tmp_path, monkeypatch):
    manifest = tmp_path / "manifest.jsonl"
    original_row = {"repo": "o/r", "number": 42}
    replacement_row = {"repo": "o/r", "number": 43}
    original = (json.dumps(original_row) + "\n").encode()
    replacement = (json.dumps(replacement_row) + "\n").encode()
    manifest.write_bytes(original)
    real_read_bytes = Path.read_bytes
    reads = 0

    def replace_after_snapshot(path):
        nonlocal reads
        content = real_read_bytes(path)
        if path == manifest:
            reads += 1
            path.write_bytes(replacement)
        return content

    monkeypatch.setattr(Path, "read_bytes", replace_after_snapshot)
    entries, digest = bench.load_manifest_snapshot(manifest)

    assert entries == [original_row]
    assert digest == hashlib.sha256(original).hexdigest()
    assert reads == 1
    assert real_read_bytes(manifest) == replacement


def test_shared_campaign_requires_manifest_digest_before_opening_input():
    with pytest.raises(
        ValueError, match="shared campaign-cap route runs require expected_budget_manifest_sha256"
    ):
        bench.run(
            "missing-manifest.jsonl",
            "out.jsonl",
            workers=1,
            limit=None,
            experiment_id="route-openai-v1",
            spend_cap_id="week4-campaign-v1",
            experiment_budget_usd="300.00",
            run_tag="route-openai-v1",
            review_budget_usd="0.50",
            max_completion_tokens=1024,
            max_rpc_cost_usd="0.50",
            provider_only="openai",
        )


def test_shared_campaign_rejects_manifest_replacement_before_preflight(tmp_path, monkeypatch):
    manifest = tmp_path / "manifest.jsonl"
    original = {
        "repo": "o/r", "number": 42,
        "base_sha": PR["base_sha"], "head_sha": PR["head_sha"],
    }
    manifest.write_text(json.dumps(original) + "\n")
    authorized_digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
    substituted = {**original, "number": 43}
    manifest.write_text(json.dumps(substituted) + "\n")
    ledger = bench.DEFAULT_BENCHMARK_SPEND_DB
    before = ledger.read_bytes()
    monkeypatch.setattr(
        bench, "fetch_pr_refs", lambda *_: pytest.fail("source preflight ran before digest check")
    )
    monkeypatch.setattr(
        bench.Settings, "from_env", lambda: pytest.fail("settings loaded before digest check")
    )

    with pytest.raises(ValueError, match="budget manifest SHA-256 mismatch"):
        bench.run(
            str(manifest),
            str(tmp_path / "raw.jsonl"),
            workers=1,
            limit=None,
            experiment_id="route-openai-v1",
            spend_cap_id="week4-campaign-v1",
            experiment_budget_usd="300.00",
            run_tag="route-openai-v1",
            review_budget_usd="0.50",
            max_completion_tokens=1024,
            max_rpc_cost_usd="0.50",
            provider_only="openai",
            expected_budget_manifest_sha256=authorized_digest,
        )

    assert ledger.read_bytes() == before
    assert not (tmp_path / "raw.jsonl").exists()


def test_shared_campaign_ref_preflight_fails_before_ledger_or_model_work(
    tmp_path, monkeypatch
):
    entry = {
        "repo": "o/r",
        "number": 42,
        "base_sha": "b" * 40,
        "head_sha": "a" * 40,
    }
    manifest = tmp_path / "pinned.jsonl"
    manifest.write_text(json.dumps(entry) + "\n")
    output = tmp_path / "raw.jsonl"
    ledger = bench.DEFAULT_BENCHMARK_SPEND_DB
    before = ledger.read_bytes()
    monkeypatch.setattr(bench, "fetch_pr_refs", lambda *args: ("c" * 40, "a" * 40))
    monkeypatch.setattr(
        bench,
        "fetch_pr",
        lambda *args, **kwargs: pytest.fail("full PR fetch ran before preflight"),
    )

    with pytest.raises(RuntimeError, match="source_ref_mismatch"):
        bench.run(
            str(manifest),
            str(output),
            workers=1,
            limit=None,
            experiment_id="week4-openai-v1",
            spend_cap_id="week4-campaign-v1",
            experiment_budget_usd="300.00",
            run_tag="week4-openai-v1",
            review_budget_usd="300.00",
            max_completion_tokens=1024,
            max_rpc_cost_usd="0.50",
            expected_budget_manifest_sha256=hashlib.sha256(manifest.read_bytes()).hexdigest(),
            provider_only="openai",
        )

    assert ledger.read_bytes() == before
    assert not output.exists()


def test_run_rejects_output_reuse_across_repo_context_arms(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for var in (
        "REVIEW_MODEL", "REVIEW_BASE_URL", "REVIEW_API_KEY", "REVIEW_REPO_CONTEXT",
        "NOUS_API_KEY", "OPENROUTER_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("REVIEW_BASE_URL", "https://openrouter.ai/api/v1")
    monkeypatch.setenv("REVIEW_MODEL", "z-ai/glm-5.3-flash")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    manifest = tmp_path / "manifest.jsonl"
    manifest.write_text(json.dumps({
        "repo": "o/r", "number": 1,
        "base_sha": PR["base_sha"], "head_sha": PR["head_sha"],
    }) + "\n")
    out = tmp_path / "shared-results.jsonl"
    reviews = []

    def fake_review(pr, settings, *, budget=None):
        reviews.append(settings.repo_context)
        attempt_id = f"context-{settings.repo_context}"
        fingerprint = hashlib.sha256(attempt_id.encode()).hexdigest()
        assert budget is not None
        budget.reserve(
            attempt_id, Decimal("0.001"), request_fingerprint=fingerprint
        )
        budget.settle(
            attempt_id,
            Decimal("0.0001"),
            details={
                "request_fingerprint": fingerprint,
                "requested_model": settings.model,
                "requested_provider": "provider-a",
                "model": settings.model,
                "provider": "provider-a",
                "quantization": "fp8",
                "price_policy_id": "offline-test-price",
                "cost_basis": "offline_test_usage",
                "prompt_tokens": 1,
                "completion_tokens": 1,
                "actual_cost_usd": "0.0001",
                "attestation_valid": True,
            },
        )
        return [_c()]

    monkeypatch.setattr(bench, "fetch_pr", lambda repo, number: dict(PR, number=number))
    monkeypatch.setattr(bench, "review_pr", fake_review)
    common = {
        "experiment_id": "week35-v1",
        "experiment_budget_usd": "40.00",
        "review_budget_usd": "40.00",
        "max_completion_tokens": 1024,
        "provider_only": "provider-a",
    }

    assert bench.run(
        str(manifest), str(out), workers=1, limit=None,
        run_tag="week35-prompt-v1", **common,
    ) == 0
    assert reviews == [False]

    monkeypatch.setenv("REVIEW_REPO_CONTEXT", "true")
    with pytest.raises(ValueError, match="artifact scope"):
        bench.run(
            str(manifest), str(out), workers=1, limit=None,
            run_tag="week35-context-v1", **common,
        )
    assert reviews == [False]


def test_run_refuses_unbudgeted_model_path_before_loading_settings(tmp_path, monkeypatch):
    manifest = tmp_path / "manifest.jsonl"
    manifest.write_text(json.dumps({"repo": "o/r", "number": 1}) + "\n")
    out = tmp_path / "results.jsonl"
    monkeypatch.setattr(
        bench.Settings,
        "from_env",
        lambda: pytest.fail("settings must not load before budget validation"),
    )

    with pytest.raises(ValueError, match="budgeted spend settings are required"):
        bench.run(str(manifest), str(out), workers=1, limit=None)

    assert not out.exists()


def test_validate_serving_identity_accepts_shared_campaign_cap(tmp_path):
    base_url = "https://api.openai.com/v1"
    settings = Settings(
        base_url=base_url,
        api_key="test-key",
        model="gpt-6-luna",
        min_confidence=0.5,
        allow_nits=False,
        reasoning="medium",
        routes=(Route("openai", base_url, ("gpt-6-luna",), "test-key"),),
    )
    entry = {
        "repo": "o/r",
        "number": 42,
        "base_sha": PR["base_sha"],
        "head_sha": PR["head_sha"],
    }
    manifest = tmp_path / "manifest.jsonl"
    manifest.write_text(json.dumps(entry) + "\n")
    manifest_sha256 = hashlib.sha256(manifest.read_bytes()).hexdigest()
    spend = bench.BenchmarkSpend(
        experiment_id="route-openai-v1",
        spend_cap_id="week4-campaign-v1",
        experiment_budget_usd="300.00",
        run_tag="route-openai-v1",
        review_budget_usd="0.50",
        max_completion_tokens=1024,
        max_rpc_cost_usd="0.50",
        budget_manifest_sha256=manifest_sha256,
        manifest_entries=[entry],
        settings=settings,
    )
    budget = spend.for_pr("o/r", 42, PR)
    attempt_id = "serving-validation-attempt"
    assert budget.reserve(attempt_id, Decimal("0.50"))
    budget.settle(
        attempt_id,
        Decimal("0.0001"),
        details={
            "requested_model": "gpt-6-luna",
            "model": "gpt-6-luna",
            "provider": "openai",
            "quantization": "fp16",
            "price_policy_id": spend.price_policy_id,
            "cost_basis": "conservative_uncached_usage_upper_bound",
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "actual_cost_usd": "0.0001",
            "attestation_valid": True,
        },
    )
    attestation = spend.attestation(budget)
    assert attestation is not None
    results = tmp_path / "shared-cap.jsonl"
    results.write_text(
        json.dumps({
            "repo": entry["repo"],
            "number": entry["number"],
            "repo_base_sha": entry["base_sha"],
            "repo_head_sha": entry["head_sha"],
            "status": "ok",
            "benchmark_run": spend.run_identity,
            "engine_comments": [],
            "matched": [],
            "gt_issues": [{
                "id": "serving-issue", "kind": "body", "line": None,
                "severity": "high", "title": "Serving issue",
                "description": "A valid scored ground-truth issue",
                "files": [], "matched": False,
            }],
            "metrics": {
                "engine_comments": 0, "matched": 0, "nits": 0,
                "gt_issues": 1, "matched_gt": 0, "precision": 0.0, "recall": 0.0,
            },
            "spend_attestation": attestation,
        })
        + "\n"
    )
    assert bench.validate_serving_identity([results], manifest) == 0

    valid_record = json.loads(results.read_text())
    incomplete_record = dict(valid_record)
    for field in ("engine_comments", "matched", "gt_issues"):
        incomplete_record.pop(field)
    incomplete_record["metrics"] = {
        "engine_comments": 1, "matched": 1, "nits": 0,
        "gt_issues": 1, "matched_gt": 1, "precision": 1.0, "recall": 1.0,
    }
    results.write_text(json.dumps(incomplete_record) + "\n")
    assert bench.validate_serving_identity([results], manifest) == 1
    results.write_text(json.dumps(valid_record) + "\n")

    for field, value in (
        ("served_model", "forged-model"),
        ("provider", "forged-provider"),
        ("quantization", "forged-quantization"),
    ):
        record = json.loads(results.read_text())
        record["spend_attestation"] = dict(attestation, **{field: value})
        results.write_text(json.dumps(record) + "\n")
        assert bench.validate_serving_identity([results], manifest) == 1

    record = json.loads(results.read_text())
    record["spend_attestation"] = dict(
        attestation, job_id="missing-job", attempt_id="missing-attempt"
    )
    results.write_text(json.dumps(record) + "\n")
    assert bench.validate_serving_identity([results], manifest) == 1

    results.write_text(json.dumps({
        "repo": entry["repo"],
        "number": entry["number"],
        "repo_base_sha": entry["base_sha"],
        "repo_head_sha": entry["head_sha"],
        "status": "ok",
        "benchmark_run": spend.run_identity,
        "spend_attestation": attestation,
    }) + "\n")
    mismatched = dict(attestation, budget_manifest_sha256="0" * 64)
    record = json.loads(results.read_text())
    record["spend_attestation"] = mismatched
    results.write_text(json.dumps(record) + "\n")
    assert bench.validate_serving_identity([results], manifest) == 1

    unbound = json.loads(json.dumps({
        "repo": entry["repo"],
        "number": entry["number"],
        "repo_base_sha": entry["base_sha"],
        "repo_head_sha": entry["head_sha"],
        "status": "ok",
        "benchmark_run": {
            key: value
            for key, value in spend.run_identity.items()
            if key != "budget_manifest_sha256"
        },
        "spend_attestation": {
            key: value
            for key, value in attestation.items()
            if key != "budget_manifest_sha256"
        },
    }))
    results.write_text(json.dumps(unbound) + "\n")
    assert bench.validate_serving_identity([results], manifest) == 1

    bound_record = dict(unbound)
    bound_record["benchmark_run"] = spend.run_identity
    bound_record["spend_attestation"] = attestation
    results.write_text(json.dumps(bound_record) + "\n")
    with sqlite3.connect(bench.DEFAULT_BENCHMARK_SPEND_DB) as conn:
        conn.execute(
            "UPDATE benchmark_spend_cap_manifests SET budget_manifest_sha256 = ? "
            "WHERE spend_cap_id = ?",
            ("0" * 64, "week4-campaign-v1"),
        )
    assert bench.validate_serving_identity([results], manifest) == 1


def test_validate_serving_identity_rejects_repo_context_drift_from_persisted_scope(
    tmp_path, capsys
):
    entry = {
        "repo": "o/r",
        "number": 42,
        "base_sha": PR["base_sha"],
        "head_sha": PR["head_sha"],
    }
    manifest = tmp_path / "manifest.jsonl"
    manifest.write_text(json.dumps(entry) + "\n")
    manifest_sha256 = hashlib.sha256(manifest.read_bytes()).hexdigest()
    paths = []
    for arm in ("prompt", "context"):
        experiment_id = f"route-{arm}-v1"
        _, records = _seed_attested_run(
            experiment_id=experiment_id,
            run_tag=experiment_id,
            manifest_entries=[entry],
            settings=_openrouter_test_settings(repo_context=False),
            experiment_budget_usd="300.00",
            review_budget_usd="0.50",
            spend_cap_id="week4-context-campaign-v1",
            budget_manifest_sha256=manifest_sha256,
            max_rpc_cost_usd="0.50",
        )
        if arm == "context":
            records[0]["benchmark_run"]["repo_context"] = True
        path = tmp_path / f"{arm}.jsonl"
        path.write_text(json.dumps(records[0]) + "\n")
        paths.append(path)

    assert bench.validate_serving_identity(paths, manifest) == 1
    assert "run metadata does not match its persisted scope" in capsys.readouterr().err


def test_validate_serving_identity_rejects_provider_or_quantization_drift(tmp_path):
    entries = [
        {"repo": "o/r", "number": number,
         "base_sha": PR["base_sha"], "head_sha": PR["head_sha"]}
        for number in (1, 2)
    ]
    _, prompt_records = _seed_attested_run(
        experiment_id="week35",
        run_tag="week35-prompt-v1",
        manifest_entries=entries,
        settings=_openrouter_test_settings(repo_context=False),
    )
    _, context_records = _seed_attested_run(
        experiment_id="week35",
        run_tag="week35-context-v1",
        manifest_entries=entries,
        settings=_openrouter_test_settings(repo_context=True),
    )
    paths = [tmp_path / "prompt.jsonl", tmp_path / "context.jsonl"]
    paths[0].write_text("".join(json.dumps(row) + "\n" for row in prompt_records))
    paths[1].write_text("".join(json.dumps(row) + "\n" for row in context_records))

    assert bench.validate_serving_identity(paths) == 0
    assert bench.validate_serving_identity([paths[0], paths[0]]) == 1
    manifest = tmp_path / "manifest.jsonl"
    manifest.write_text("".join(
        json.dumps({"repo": "o/r", "number": number,
                    "base_sha": PR["base_sha"], "head_sha": PR["head_sha"]}) + "\n"
        for number in (1, 2)
    ))
    assert bench.main([
        "--validate-serving", *(str(path) for path in paths),
        "--validate-manifest", str(manifest),
    ]) == 0

    changed = [dict(row) for row in context_records]
    changed[0] = {
        **changed[0],
        "spend_attestation": dict(
            changed[0]["spend_attestation"], quantization="bf16"
        ),
    }
    paths[1].write_text("".join(json.dumps(row) + "\n" for row in changed))
    assert bench.validate_serving_identity(paths) == 1

    changed = [dict(row) for row in context_records]
    changed[0] = {
        **changed[0],
        "spend_attestation": dict(
            changed[0]["spend_attestation"], experiment_id="week35-other"
        ),
    }
    paths[1].write_text("".join(json.dumps(row) + "\n" for row in changed))
    assert bench.validate_serving_identity(paths) == 1

    alternate_ledger_id = "f" * 64
    changed = [dict(row) for row in context_records]
    changed[0] = {
        **changed[0],
        "benchmark_run": dict(
            changed[0]["benchmark_run"], ledger_id=alternate_ledger_id
        ),
        "spend_attestation": dict(
            changed[0]["spend_attestation"],
            spend_ledger_id=alternate_ledger_id,
        ),
    }
    paths[1].write_text("".join(json.dumps(row) + "\n" for row in changed))
    assert bench.validate_serving_identity(paths) == 1


def test_validate_serving_identity_requires_complete_equal_arm_keys(tmp_path, capsys):
    entries = [
        {"repo": "o/r", "number": number,
         "base_sha": PR["base_sha"], "head_sha": PR["head_sha"]}
        for number in (1, 2)
    ]
    _, prompt_records = _seed_attested_run(
        experiment_id="week35",
        run_tag="week35-prompt-v1",
        manifest_entries=entries,
        settings=_openrouter_test_settings(repo_context=False),
    )
    _, context_records = _seed_attested_run(
        experiment_id="week35",
        run_tag="week35-context-v1",
        manifest_entries=entries,
        settings=_openrouter_test_settings(repo_context=True),
    )
    prompt = tmp_path / "prompt.jsonl"
    context = tmp_path / "context.jsonl"
    prompt.write_text("".join(json.dumps(row) + "\n" for row in prompt_records))
    context.write_text(json.dumps(context_records[0]) + "\n")
    manifest = tmp_path / "manifest.jsonl"
    manifest.write_text("".join(
        json.dumps({"repo": "o/r", "number": number,
                    "base_sha": PR["base_sha"], "head_sha": PR["head_sha"]}) + "\n"
        for number in (1, 2)
    ))

    assert bench.validate_serving_identity([prompt, context], manifest) == 1
    assert "missing" in capsys.readouterr().err


def test_validate_serving_identity_rejects_unpersisted_run_scope(tmp_path, capsys):
    DeliveryStore(bench.DEFAULT_BENCHMARK_SPEND_DB).register_spend_cap(
        "week4-full-v1", "2.00"
    )
    run_identity = {
        "run_tag": "week4-full-v1",
        "scope_sha256": "c" * 64,
        "repo_context": True,
        "ledger_id": bench.benchmark_spend_ledger_id(),
    }
    results = tmp_path / "full.jsonl"
    results.write_text(json.dumps({
        "repo": "o/r", "number": 1,
        "repo_base_sha": PR["base_sha"], "repo_head_sha": PR["head_sha"],
        "status": "ok", "benchmark_run": run_identity,
        "spend_attestation": {
            "served_model": "z-ai/glm-5.3-flash", "provider": "provider-a",
            "quantization": "fp8", "attestation_valid": True,
            "experiment_id": "week4-full-v1",
            "spend_ledger_id": bench.benchmark_spend_ledger_id(),
            "experiment_spend": {"limit_usd": "2.00"},
        },
    }) + "\n")
    manifest = tmp_path / "manifest.jsonl"
    manifest.write_text(json.dumps({
        "repo": "o/r", "number": 1,
        "base_sha": PR["base_sha"], "head_sha": PR["head_sha"],
    }) + "\n")

    assert bench.validate_serving_identity([results], manifest) == 1
    assert "benchmark run scope does not match its persisted identity" in capsys.readouterr().err

    with sqlite3.connect(bench.DEFAULT_BENCHMARK_SPEND_DB) as conn:
        conn.execute(
            "CREATE TABLE benchmark_spend_scopes "
            "(run_tag TEXT PRIMARY KEY, scope_sha256 TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO benchmark_spend_scopes VALUES (?, ?)",
            (run_identity["run_tag"], run_identity["scope_sha256"]),
        )
    conn.close()
    assert bench.validate_serving_identity([results], manifest) == 1


def test_validate_serving_identity_accepts_one_complete_full_run(tmp_path):
    entries = [{
        "repo": "o/r", "number": 1,
        "base_sha": PR["base_sha"], "head_sha": PR["head_sha"],
    }]
    _, records = _seed_attested_run(
        experiment_id="week4-full-v1",
        run_tag="week4-full-v1",
        manifest_entries=entries,
        settings=_openrouter_test_settings(repo_context=True),
        experiment_budget_usd="2.00",
        review_budget_usd="0.50",
    )
    results = tmp_path / "full.jsonl"
    results.write_text(json.dumps(records[0]) + "\n")
    manifest = tmp_path / "manifest.jsonl"
    manifest.write_text(json.dumps(entries[0]) + "\n")

    assert bench.validate_serving_identity([results], manifest) == 0


def test_serving_validation_rejects_artifacts_after_spend_ledger_loss(tmp_path):
    entries = [{
        "repo": "o/r", "number": 42,
        "base_sha": PR["base_sha"], "head_sha": PR["head_sha"],
    }]
    _, records = _seed_attested_run(
        experiment_id="week35-v1",
        run_tag="week35-prompt-v1",
        manifest_entries=entries,
        settings=_openrouter_test_settings(repo_context=False),
        experiment_budget_usd="40.00",
        review_budget_usd="0.50",
    )
    results = tmp_path / "results.jsonl"
    results.write_text(json.dumps(records[0]) + "\n")
    manifest = tmp_path / "manifest.jsonl"
    manifest.write_text(json.dumps(entries[0]) + "\n")

    assert bench.validate_serving_identity([results], manifest) == 0

    for path in (
        bench.DEFAULT_BENCHMARK_SPEND_DB,
        Path(f"{bench.DEFAULT_BENCHMARK_SPEND_DB}-wal"),
        Path(f"{bench.DEFAULT_BENCHMARK_SPEND_DB}-shm"),
    ):
        path.unlink(missing_ok=True)

    assert bench.validate_serving_identity([results], manifest) == 1
    assert bench.benchmark_spend_ledger_id() is None
    with pytest.raises(RuntimeError, match="refusing to reset its cap"):
        bench._ensure_benchmark_spend_ledger()


def test_run_limit_zero_processes_nothing(tmp_path, monkeypatch, capsys):
    """--limit 0 must process nothing. `if limit:` treats 0 as falsy and
    runs the whole manifest — the footgun that once launched a real
    3,484-PR run."""
    monkeypatch.chdir(tmp_path)
    for var in ("REVIEW_MODEL", "REVIEW_BASE_URL", "REVIEW_API_KEY",
                "NOUS_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("REVIEW_BASE_URL", "https://openrouter.ai/api/v1")
    monkeypatch.setenv("REVIEW_MODEL", "z-ai/glm-5.3-flash")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    manifest = tmp_path / "manifest.jsonl"
    manifest.write_text("\n".join(json.dumps(e) for e in [
        {"repo": "o/r", "number": number,
         "base_sha": PR["base_sha"], "head_sha": PR["head_sha"]}
        for number in (1, 2)]) + "\n")
    out = tmp_path / "results.jsonl"
    rc = bench.run(
        str(manifest), str(out), workers=1, limit=0,
        experiment_id="week35-zero",
        experiment_budget_usd="1.00", run_tag="test-limit-zero",
        review_budget_usd="0.02", max_completion_tokens=100,
        provider_only="test-provider",
    )
    assert rc == 0
    assert not out.exists() or out.read_text().strip() == ""
    assert "0 to do" in capsys.readouterr().out


def test_error_manifest_and_retry_merge_preserve_exact_manifest(tmp_path):
    manifest = tmp_path / "manifest.jsonl"
    entries = [
        {"repo": "o/r", "number": number,
         "base_sha": PR["base_sha"], "head_sha": PR["head_sha"]}
        for number in (1, 2)
    ]
    manifest.write_text("".join(json.dumps(entry) + "\n" for entry in entries))
    spend, seeded_records = _seed_attested_run(
        experiment_id="test-run-experiment",
        run_tag="test-run",
        manifest_entries=entries,
        settings=_openrouter_test_settings(),
    )
    run_identity = spend.run_identity
    raw = tmp_path / "raw.jsonl"
    raw_success = {**seeded_records[0], "token": "base"}
    raw.write_text("\n".join([
        json.dumps(raw_success),
        json.dumps({"repo": "o/r", "number": 2, "status": "error", "error": "timeout",
                    "benchmark_run": run_identity}),
    ]) + "\n")
    retry_manifest = tmp_path / "retry-manifest.jsonl"

    assert bench.write_error_manifest(raw, retry_manifest) == 1
    assert [json.loads(line) for line in retry_manifest.read_text().splitlines()] == [
        {"repo": "o/r", "number": 2}
    ]

    retry = tmp_path / "retry.jsonl"
    retry_success = {**seeded_records[1], "token": "retry"}
    retry.write_text(json.dumps(retry_success) + "\n")
    merged = tmp_path / "complete.jsonl"
    assert bench.merge_results(manifest, [raw, retry], merged) == 2
    rows = [json.loads(line) for line in merged.read_text().splitlines()]
    assert [(row["number"], row["token"]) for row in rows] == [
        (1, "base"), (2, "retry")
    ]

    changed_scope_retry = tmp_path / "changed-scope-retry.jsonl"
    changed_scope_retry.write_text(json.dumps({
        "repo": "o/r", "number": 2, "status": "ok", "token": "retry",
        "repo_base_sha": PR["base_sha"], "repo_head_sha": PR["head_sha"],
        "benchmark_run": {**run_identity, "run_tag": "other-arm"},
    }) + "\n")
    with pytest.raises(ValueError, match="different benchmark run scope"):
        bench.merge_results(manifest, [raw, changed_scope_retry], tmp_path / "mixed.jsonl")

    duplicate_success = tmp_path / "duplicate-success.jsonl"
    duplicate_success.write_text(json.dumps({
        "repo": "o/r", "number": 1, "status": "ok", "token": "second",
        "repo_base_sha": PR["base_sha"], "repo_head_sha": PR["head_sha"],
        "benchmark_run": run_identity,
    }) + "\n")
    with pytest.raises(ValueError, match="duplicate successful result"):
        bench.merge_results(manifest, [raw, retry, duplicate_success], tmp_path / "bad.jsonl")


def test_pin_manifest_cli_freezes_source_refs_without_model_calls(tmp_path, monkeypatch, capsys):
    manifest = tmp_path / "keys.jsonl"
    manifest.write_text("".join(
        json.dumps({"repo": "o/r", "number": number}) + "\n"
        for number in (2, 1)
    ))
    calls = []

    def fake_fetch(repo, number):
        calls.append((repo, number))
        return {**PR, "number": number, "head_sha": hex(number)[2:] * 40}

    monkeypatch.setattr(bench, "fetch_pr", fake_fetch)
    pinned = tmp_path / "pinned.jsonl"

    assert bench.main([
        "--pin-manifest", "--manifest", str(manifest), "--out", str(pinned),
        "--workers", "2",
    ]) == 0
    rows = [json.loads(line) for line in pinned.read_text().splitlines()]
    assert len(rows) == 2
    assert [(row["repo"], row["number"]) for row in rows] == [("o/r", 2), ("o/r", 1)]
    assert [row["head_sha"] for row in rows] == ["2" * 40, "1" * 40]
    assert sorted(calls) == [("o/r", 1), ("o/r", 2)]
    assert "pinned base/head SHAs for 2 PRs" in capsys.readouterr().out


def test_aggregate_prints_totals(tmp_path, capsys):
    recs = tmp_path / "results.jsonl"
    for n in (1, 2):
        comment = {
            "path": "a.py", "line": 10, "severity": "major",
            "category": "correctness", "title": "lock dropped before read",
            "body": "lock is dropped before the map read", "confidence": 0.9,
        }
        rec = {
            "repo": "o/r", "number": n, "status": "ok",
            "repo_base_sha": PR["base_sha"], "repo_head_sha": PR["head_sha"],
            "engine_comments": [comment],
            "matched": [{"comment": comment, "issue_id": "lc0"}],
            "gt_issues": [
                {"id": "lc0", "kind": "line", "line": 10, "severity": "medium",
                 "title": "Issue", "description": "Lock dropped before read",
                 "files": ["a.py"], "matched": True},
                {"id": "lc1", "kind": "line", "line": 20, "severity": "medium",
                 "title": "Other issue", "description": "Other finding",
                 "files": ["a.py"], "matched": False},
            ],
            "metrics": {"engine_comments": 1, "matched": 1, "nits": 0,
                        "gt_issues": 2, "matched_gt": 1,
                        "precision": 1.0, "recall": 0.5},
        }
        with recs.open("a") as fh:
            fh.write(json.dumps(rec) + "\n")
    rc = bench.aggregate(str(recs))
    out = capsys.readouterr().out
    assert rc == 0
    assert "scored PRs: 2" in out
    assert "mechanical matcher precision (upper bound): 1.000" in out
    assert "mechanical matcher recall (unverified):  0.500" in out
    assert "unmatched engine comments (noise OR humans-missed): 0" in out


def test_aggregate_counts_duplicate_title_unmatched_by_full_identity(tmp_path, capsys):
    matched = {
        "path": "a.py",
        "line": 1,
        "severity": "minor",
        "category": "correctness",
        "title": "same",
        "body": "matched",
        "confidence": 0.8,
    }
    unmatched = {
        "path": "a.py",
        "line": 2,
        "severity": "minor",
        "category": "correctness",
        "title": "same",
        "body": "unmatched",
        "confidence": 0.8,
    }
    rec = {
        "repo": "o/r",
        "number": 1,
        "repo_base_sha": PR["base_sha"],
        "repo_head_sha": PR["head_sha"],
        "status": "ok",
        "engine_comments": [matched, unmatched],
        "matched": [{"comment": matched, "issue_id": "g1"}],
        "gt_issues": [{
            "id": "g1", "kind": "body", "line": None, "severity": "high",
            "title": "Issue", "description": "A verified issue",
            "files": ["a.py"], "matched": True,
        }],
        "metrics": {
            "engine_comments": 2,
            "matched": 1,
            "nits": 0,
            "gt_issues": 1,
            "matched_gt": 1,
            "precision": 0.5,
            "recall": 1.0,
        },
    }
    results = tmp_path / "results.jsonl"
    results.write_text(json.dumps(rec) + "\n")

    assert bench.aggregate(str(results)) == 0

    assert (
        "unmatched engine comments (noise OR humans-missed): 1"
        in capsys.readouterr().out
    )


# ── matcher proximity (regression) ────────────────────────────────────
#
# The first benchmark fed the matcher's "within LINE_TOLERANCE" rule the
# positions of the HUMAN review comments (any comment in the file), so
# any engine comment within 50 lines of any human comment matched with
# zero textual agreement. A first fix fed it real diff hunks, which are
# dense and degenerated the rule to "anywhere in a changed file"
# (precision inflated to 0.826). Proximity now means the engine comment
# sits at the same code region as THAT issue's anchor line.

PATCH = "\n".join(
    [
        "@@ -10,3 +20,4 @@ def f():",
        " ctx",
        "+added",
        " ctx2",
        "@@ -290,2 +300,3 @@ def g():",
        " ctx",
        "-gone",
        "+added",
    ]
)


def test_proximity_match_requires_the_issue_anchor(tmp_path, monkeypatch):
    """Regression: an engine comment near a HUMAN comment's line but far
    from that issue's own anchor must NOT match on proximity alone."""
    pr = {
        "number": 9,
        "title": "t",
        "body": "",
        "base_sha": "b" * 40,
        "head_sha": "c" * 40,
        "files": [{"path": "src/a.py", "patch": PATCH}],
        "line_comments": [
            {
                "path": "src/a.py",
                "line": 281,
                "user": "alice",
                "body": "completely unrelated note about something else entirely "
                "here in the middle of the file with no shared words",
            },
        ],
        "reviews": [],
    }
    monkeypatch.setattr(bench, "fetch_pr", lambda repo, number: pr)
    monkeypatch.setattr(bench, "review_pr", lambda pr, settings: [_c(line=21)])
    rec = bench.process_one({"repo": "o/r", "number": 9}, _Settings())
    # the comment is far from the human comment's anchor (281) and shares
    # <3 significant tokens: no match
    assert rec["metrics"]["matched"] == 0
    assert rec["metrics"]["precision"] == 0.0


def test_proximity_matches_the_issue_anchor(tmp_path, monkeypatch):
    """The same comment 20 lines from the anchor matches (the intended
    semantics: same code region as that human comment)."""
    pr = {
        "number": 9,
        "title": "t",
        "body": "",
        "base_sha": "b" * 40,
        "head_sha": "c" * 40,
        "files": [{"path": "src/a.py", "patch": PATCH}],
        "line_comments": [
            {
                "path": "src/a.py",
                "line": 281,
                "user": "alice",
                "body": "completely unrelated note about something else entirely "
                "here in the middle of the file with no shared words",
            },
        ],
        "reviews": [],
    }
    monkeypatch.setattr(bench, "fetch_pr", lambda repo, number: pr)
    monkeypatch.setattr(bench, "review_pr", lambda pr, settings: [_c(line=301)])
    rec = bench.process_one({"repo": "o/r", "number": 9}, _Settings())
    assert rec["metrics"]["matched"] == 1
    assert rec["metrics"]["precision"] == 1.0


def test_load_done_rejects_attestation_for_missing_persisted_attempt(tmp_path):
    entries = [{
        "repo": "o/r", "number": 1,
        "base_sha": "b" * 40, "head_sha": "c" * 40,
    }]
    spend, records = _seed_attested_run(
        experiment_id="persisted-attempt-v1",
        run_tag="persisted-attempt-v1",
        manifest_entries=entries,
        settings=_openrouter_test_settings(),
    )
    records[0]["spend_attestation"]["attempt_id"] = "missing-attempt"
    path = tmp_path / "forged-attempt.jsonl"
    path.write_text(json.dumps(records[0]) + "\n")

    with pytest.raises(ValueError, match="persisted attempt"):
        bench.load_done(path, expected_run=spend.run_identity)


def test_merge_results_rejects_run_bound_row_without_spend_attestation(tmp_path):
    entries = [{
        "repo": "o/r", "number": 1,
        "base_sha": "b" * 40, "head_sha": "c" * 40,
    }]
    _, records = _seed_attested_run(
        experiment_id="merge-attestation-v1",
        run_tag="merge-attestation-v1",
        manifest_entries=entries,
        settings=_openrouter_test_settings(),
    )
    records[0].pop("spend_attestation")
    manifest = tmp_path / "manifest.jsonl"
    raw = tmp_path / "raw.jsonl"
    output = tmp_path / "complete.jsonl"
    manifest.write_text(json.dumps(entries[0]) + "\n")
    raw.write_text(json.dumps(records[0]) + "\n")

    with pytest.raises(ValueError, match="persisted spend|spend attestation"):
        bench.merge_results(manifest, [raw], output)

    assert not output.exists()


def test_aggregate_rejects_empty_benchmark_run_marker(tmp_path, capsys):
    record = _valid_ok_resume_record()
    record["benchmark_run"] = {}
    results = tmp_path / "empty-run-marker.jsonl"
    results.write_text(json.dumps(record) + "\n")

    with pytest.raises(ValueError, match="invalid status=ok"):
        bench.aggregate(str(results))

    assert capsys.readouterr().out == ""


def test_aggregate_rejects_run_bound_row_without_persisted_attempt(tmp_path, capsys):
    entries = [{
        "repo": "o/r", "number": 1,
        "base_sha": "b" * 40, "head_sha": "c" * 40,
    }]
    _, records = _seed_attested_run(
        experiment_id="aggregate-attempt-v1",
        run_tag="aggregate-attempt-v1",
        manifest_entries=entries,
        settings=_openrouter_test_settings(),
    )
    records[0]["spend_attestation"]["attempt_id"] = "missing-attempt"
    results = tmp_path / "unsettled-row.jsonl"
    results.write_text(json.dumps(records[0]) + "\n")

    with pytest.raises(ValueError, match="persisted spend evidence"):
        bench.aggregate(str(results))

    assert capsys.readouterr().out == ""


def test_aggregate_rejects_duplicate_successful_pr_keys(tmp_path, capsys):
    record = _valid_ok_resume_record()
    results = tmp_path / "duplicate-successes.jsonl"
    results.write_text(json.dumps(record) + "\n" + json.dumps(record) + "\n")

    with pytest.raises(ValueError, match="duplicate successful PR"):
        bench.aggregate(str(results))

    assert capsys.readouterr().out == ""
