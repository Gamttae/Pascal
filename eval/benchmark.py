"""Scale benchmark: blind review of many PRs, scored against human review
comments.

For each PR in a manifest:
  1. fetch the PR (title, body, files, review comments) via gh — the engine
     NEVER sees the review comments; they are ground truth only,
  2. review it with engine.reviewer (LLM responses cached per model+prompt),
  3. score engine comments against human review comments,
  4. append the full record to a results JSONL.

Runs require a frozen manifest containing exact base/head SHAs, one pinned
OpenRouter provider, a per-PR ceiling, and a durable shared experiment cap.
Each model send reserves against both caps before transport. Results are
resumable, but error rows are retried only through a fresh error-only manifest
and merged into a separate exact-coverage artifact.

    unset PYTHONPATH
    .venv/bin/python -m eval.benchmark --manifest data/manifest.jsonl \
        --budget-manifest data/full-pinned-manifest.jsonl \
        --out data/results.jsonl --workers 4 --limit 200 \
        --experiment-id week35 --experiment-budget-usd "$W35_TOTAL_CAP_USD" \
        --run-tag week35-prompt-v1 --max-review-cost-usd "$W35_TOTAL_CAP_USD" \
        --max-completion-tokens 1024 --provider-only "$W35_PROVIDER_NAME"
    .venv/bin/python -m eval.benchmark --aggregate data/results.jsonl
"""
from __future__ import annotations

import argparse
import errno
import fcntl
import hashlib
import json
import os
import pwd
import re
import sqlite3
import statistics
import stat
import sys
import tempfile
import threading
import uuid
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import replace
from decimal import Decimal, InvalidOperation
from pathlib import Path

from delivery.store import BudgetExceeded, DeliveryStore
from engine import providers
from engine.budget import ReviewBudget, RpcBudgetExceeded, SpendAttemptUnsettled
from engine.config import Settings
from engine.gate import filter_added_line_comments
from engine.prompt import PROMPT_VERSION
from engine.reviewer import review_pr
from engine.schema import Comment
from eval import gt_review
from eval.comment_match import unmatched_comments
from eval.match import match_all
from eval.metrics import evaluate
from eval.manifest_identity import validate_corpus_identity
from eval.result_validation import (
    is_benchmark_run_identity as _is_benchmark_run_identity,
    is_complete_success_record,
)
from ingest.pull_requests import fetch_pr, fetch_pr_refs

BOT_LOGINS = {
    "dependabot[bot]", "dependabot-preview[bot]", "github-actions[bot]",
    "coderabbitai[bot]", "greptile[bot]", "codecov[bot]", "sonarcloud[bot]",
    "renovate[bot]", "stale[bot]", "github-code-scanning[bot]",
}
_RUN_TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,47}$")
_SHA_RE = re.compile(r"^(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_BENCHMARK_LEDGER_META_TABLE = "benchmark_spend_ledger_meta"
_ACCOUNT_HOME = Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
DEFAULT_BENCHMARK_SPEND_DB = (
    _ACCOUNT_HOME / ".local" / "share" / "review-agent" / "benchmark-spend.sqlite3"
)


@contextmanager
def _benchmark_lock_keys(keys: set[str]):
    ledger_path = DEFAULT_BENCHMARK_SPEND_DB.expanduser().resolve()
    lock_dir = ledger_path.parent / "run-locks"
    lock_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    handles = []
    try:
        for key in sorted(keys):
            lock_path = lock_dir / f"{key}.lock"
            handle = lock_path.open("a+b")
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            except Exception:
                handle.close()
                raise
            handles.append(handle)
        yield
    finally:
        for handle in reversed(handles):
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            handle.close()


@contextmanager
def _benchmark_run_lock(
    run_tag: str,
    out_path: str | Path,
    spend_cap_id: str,
    *,
    experiment_id: str | None = None,
):
    """Serialize processes sharing a cap, route experiment, run, or output."""
    output_identity = str(Path(out_path).expanduser().resolve())
    keys = {
        "cap-" + hashlib.sha256(spend_cap_id.encode()).hexdigest(),
        "run-" + hashlib.sha256(run_tag.encode()).hexdigest(),
        "output-" + hashlib.sha256(output_identity.encode()).hexdigest(),
    }
    if experiment_id is not None:
        keys.add("experiment-" + hashlib.sha256(experiment_id.encode()).hexdigest())
    with _benchmark_lock_keys(keys):
        yield


@contextmanager
def _benchmark_experiment_lock(experiment_id: str):
    key = "experiment-" + hashlib.sha256(experiment_id.encode()).hexdigest()
    with _benchmark_lock_keys({key}):
        yield


@contextmanager
def _benchmark_spend_cap_lock(spend_cap_id: str):
    key = "cap-" + hashlib.sha256(spend_cap_id.encode()).hexdigest()
    with _benchmark_lock_keys({key}):
        yield


def _benchmark_spend_ledger_marker(path: Path) -> Path:
    return path.with_name(f"{path.name}.identity")


def _ensure_benchmark_spend_ledger() -> str:
    """Create/read the durable ledger instance identity under a write lock."""
    path = DEFAULT_BENCHMARK_SPEND_DB.expanduser().resolve()
    marker = _benchmark_spend_ledger_marker(path)
    if marker.exists() and not path.is_file():
        raise RuntimeError(
            "canonical benchmark spend ledger is missing; refusing to reset its cap"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10.0)
    try:
        conn.execute("PRAGMA busy_timeout=10000")
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            f"CREATE TABLE IF NOT EXISTS {_BENCHMARK_LEDGER_META_TABLE} "
            "(singleton INTEGER PRIMARY KEY CHECK (singleton = 1), "
            "ledger_uuid TEXT NOT NULL)"
        )
        row = conn.execute(
            f"SELECT ledger_uuid FROM {_BENCHMARK_LEDGER_META_TABLE} "
            "WHERE singleton = 1"
        ).fetchone()
        if row is None:
            ledger_uuid = str(uuid.uuid4())
            conn.execute(
                f"INSERT INTO {_BENCHMARK_LEDGER_META_TABLE} VALUES (1, ?)",
                (ledger_uuid,),
            )
        else:
            ledger_uuid = row[0]
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    try:
        with marker.open("x", encoding="utf-8") as marker_file:
            marker_file.write(f"{ledger_uuid}\n")
            marker_file.flush()
            os.fsync(marker_file.fileno())
    except FileExistsError:
        try:
            marker_uuid = marker.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise RuntimeError("cannot verify benchmark spend ledger marker") from exc
        if marker_uuid != ledger_uuid:
            raise RuntimeError(
                "benchmark spend ledger identity differs from its durable marker"
            )
    return hashlib.sha256(f"{path}\0{ledger_uuid}".encode()).hexdigest()


def benchmark_spend_ledger_id() -> str | None:
    """Return the active ledger-instance identity without creating missing state."""
    path = DEFAULT_BENCHMARK_SPEND_DB.expanduser().resolve()
    if not path.is_file():
        return None
    try:
        marker_uuid = _benchmark_spend_ledger_marker(path).read_text(
            encoding="utf-8"
        ).strip()
    except OSError:
        return None
    try:
        conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=5.0)
        try:
            row = conn.execute(
                f"SELECT ledger_uuid FROM {_BENCHMARK_LEDGER_META_TABLE} "
                "WHERE singleton = 1"
            ).fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        return None
    if row is None:
        return None
    try:
        ledger_uuid = str(uuid.UUID(row[0]))
    except (TypeError, ValueError, AttributeError):
        return None
    if str(ledger_uuid) != marker_uuid:
        return None
    return hashlib.sha256(f"{path}\0{ledger_uuid}".encode()).hexdigest()


_EVALUATION_INSTALLATION_ID = 1  # local spend-ledger placeholder, never used by a worker


def pin_benchmark_provider(settings: Settings, provider_slug: str) -> Settings:
    """Constrain one evaluation run to one explicitly priced model/provider.

    If provider_slug is empty or "auto", don't pin — use the route's
    configured allowed_providers (empty = all providers for OpenRouter).
    """
    if not isinstance(provider_slug, str):
        raise ValueError("provider_only must be a string")
    model = settings.model
    # Allow empty or "auto" to mean "don't pin provider"
    if provider_slug == "" or provider_slug.lower() == "auto":
        # Narrow to the single OpenRouter route that has the model, but don't pin provider
        openrouter_candidates = [
            route
            for route in settings.routes
            if providers.is_openrouter(route.base_url) and model in route.models
        ]
        if len(openrouter_candidates) != 1:
            raise ValueError("benchmark provider/model route is not configured uniquely")
        route = openrouter_candidates[0]
        return replace(
            settings,
            base_url=route.base_url,
            api_key=route.api_key,
            model=model,
            routes=(replace(route, models=(model,)),),
        )

    if not provider_slug or provider_slug != provider_slug.strip():
        raise ValueError("provider_only must be a non-empty exact provider slug")

    model = settings.model
    direct_candidates = [
        route
        for route in settings.routes
        if route.provider == provider_slug
        and not providers.is_openrouter(route.base_url)
        and model in route.models
    ]
    if len(direct_candidates) == 1:
        route = direct_candidates[0]
        providers.direct_cost_bounds(
            route.provider,
            route.base_url,
            model,
            [{"role": "user", "content": ""}],
        )
        if provider_slug == "openai" and model != "gpt-6-luna":
            raise ValueError("benchmark requires the configured direct GPT-6 Luna route")
        pinned = replace(route, models=(model,))
        return replace(
            settings,
            base_url=pinned.base_url,
            api_key=pinned.api_key,
            model=model,
            routes=(pinned,),
        )
    if len(direct_candidates) > 1:
        raise ValueError("benchmark provider/model route is not unique")

    openrouter_candidates = [
        route
        for route in settings.routes
        if providers.is_openrouter(route.base_url) and model in route.models
    ]
    if len(openrouter_candidates) != 1:
        raise ValueError("benchmark provider/model route is not configured uniquely")
    route = openrouter_candidates[0]
    # An explicitly requested provider pins the OpenRouter route to it;
    # "auto" is handled above and never reaches here.
    # For OpenRouter, allowed_providers=() means "any upstream provider on this platform".
    # Setting it to ("openrouter",) would incorrectly filter out all upstream providers
    # (Baidu, Z.ai, DeepSeek, etc.) since none identify as "openrouter".
    openrouter_allowed = () if provider_slug == "openrouter" else (provider_slug,)
    return replace(
        settings,
        base_url=route.base_url,
        api_key=route.api_key,
        model=model,
        routes=(replace(route, models=(model,), allowed_providers=openrouter_allowed),),
    )


def _benchmark_provider_label(route) -> str:
    if providers.is_openrouter(route.base_url):
        if not route.allowed_providers:
            return "auto"
        if len(route.allowed_providers) != 1:
            raise ValueError("benchmark settings must pin exactly one provider")
        return route.allowed_providers[0]
    if route.provider in {"openai", "nous", "nvidia", "local"}:
        providers.direct_cost_bounds(
            route.provider,
            route.base_url,
            route.model,
            [{"role": "user", "content": ""}],
        )
        return route.provider
    raise ValueError("benchmark settings must pin one explicitly priced provider")


def _ensure_benchmark_experiment_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS benchmark_spend_experiments "
        "(experiment_id TEXT PRIMARY KEY, scope_sha256 TEXT NOT NULL, "
        "status TEXT NOT NULL DEFAULT 'open')"
    )
    columns = {
        row[1] for row in conn.execute("PRAGMA table_info(benchmark_spend_experiments)")
    }
    if "status" not in columns:
        conn.execute(
            "ALTER TABLE benchmark_spend_experiments "
            "ADD COLUMN status TEXT NOT NULL DEFAULT 'open'"
        )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS benchmark_spend_experiment_caps "
        "(experiment_id TEXT PRIMARY KEY, spend_cap_id TEXT NOT NULL)"
    )
    # Legacy experiments used their own ID as the cap ID. Backfill that
    # implicit mapping without changing any explicit route-to-campaign rows.
    conn.execute(
        "INSERT OR IGNORE INTO benchmark_spend_experiment_caps "
        "(experiment_id, spend_cap_id) "
        "SELECT experiment_id, experiment_id FROM benchmark_spend_experiments"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS benchmark_spend_cap_manifests "
        "(spend_cap_id TEXT PRIMARY KEY, budget_manifest_sha256 TEXT NOT NULL)"
    )


def _persisted_experiment_spend_cap_id(experiment_id: str) -> str | None:
    """Read the route-to-campaign mapping without creating or migrating state."""
    path = DEFAULT_BENCHMARK_SPEND_DB.expanduser().resolve()
    conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=10.0)
    try:
        table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' "
            "AND name = 'benchmark_spend_experiment_caps'"
        ).fetchone()
        if table is None:
            return None
        row = conn.execute(
            "SELECT spend_cap_id FROM benchmark_spend_experiment_caps "
            "WHERE experiment_id = ?",
            (experiment_id,),
        ).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def _persisted_spend_cap_manifest_sha256(spend_cap_id: str) -> str | None:
    """Read the cap's fixed manifest binding without mutating the ledger."""
    path = DEFAULT_BENCHMARK_SPEND_DB.expanduser().resolve()
    conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=10.0)
    try:
        table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' "
            "AND name = 'benchmark_spend_cap_manifests'"
        ).fetchone()
        if table is None:
            return None
        row = conn.execute(
            "SELECT budget_manifest_sha256 FROM benchmark_spend_cap_manifests "
            "WHERE spend_cap_id = ?",
            (spend_cap_id,),
        ).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def _persisted_benchmark_run_scope(run_tag: str) -> dict | None:
    """Read and verify the immutable run scope without writing ledger state."""
    path = DEFAULT_BENCHMARK_SPEND_DB.expanduser().resolve()
    conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=10.0)
    try:
        table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' "
            "AND name = 'benchmark_spend_scopes'"
        ).fetchone()
        if table is None:
            return None
        columns = {
            row[1] for row in conn.execute("PRAGMA table_info(benchmark_spend_scopes)")
        }
        if "scope_json" not in columns:
            return None
        row = conn.execute(
            "SELECT scope_sha256, scope_json FROM benchmark_spend_scopes "
            "WHERE run_tag = ?",
            (run_tag,),
        ).fetchone()
        if row is None or row[1] is None:
            return None
        scope = json.loads(row[1])
        if not isinstance(scope, dict):
            return None
        canonical = json.dumps(
            scope, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
        if hashlib.sha256(canonical.encode()).hexdigest() != row[0]:
            return None
        return {"scope_sha256": row[0], "scope": scope}
    finally:
        conn.close()


def close_benchmark_experiment(experiment_id: str) -> bool:
    """Close one route identity after its active run lock has drained."""
    if not isinstance(experiment_id, str) or not _RUN_TAG_RE.fullmatch(experiment_id):
        raise ValueError("experiment_id must be a short stable identifier")
    ledger_id = benchmark_spend_ledger_id()
    if ledger_id is None:
        raise ValueError("canonical benchmark spend ledger is missing or invalid")
    path = DEFAULT_BENCHMARK_SPEND_DB.expanduser().resolve()
    DeliveryStore(path)  # apply the spend-cap status migration before the transaction
    with _benchmark_experiment_lock(experiment_id):
        conn = sqlite3.connect(path, timeout=10.0)
        try:
            conn.execute("PRAGMA busy_timeout=10000")
            conn.execute("BEGIN IMMEDIATE")
            _ensure_benchmark_experiment_table(conn)
            experiment = conn.execute(
                "SELECT status FROM benchmark_spend_experiments "
                "WHERE experiment_id = ?",
                (experiment_id,),
            ).fetchone()
            if experiment is None:
                raise ValueError(f"unknown benchmark experiment {experiment_id!r}")
            if experiment[0] not in {"open", "closed"}:
                raise ValueError(
                    f"benchmark experiment {experiment_id!r} has invalid status"
                )
            cap_mapping = conn.execute(
                "SELECT spend_cap_id FROM benchmark_spend_experiment_caps "
                "WHERE experiment_id = ?",
                (experiment_id,),
            ).fetchone()
            spend_cap_id = cap_mapping[0] if cap_mapping else experiment_id
            cap = conn.execute(
                "SELECT status FROM spend_caps WHERE cap_id = ?", (spend_cap_id,)
            ).fetchone()
            if cap is None:
                raise ValueError(f"persisted spend cap for {spend_cap_id!r} is missing")
            if cap[0] not in {"open", "closed"}:
                raise ValueError(f"spend cap for {spend_cap_id!r} has invalid status")
            cap_users = conn.execute(
                "SELECT COUNT(*) FROM benchmark_spend_experiment_caps "
                "WHERE spend_cap_id = ?",
                (spend_cap_id,),
            ).fetchone()[0]
            close_experiment_cap = spend_cap_id == experiment_id and cap_users <= 1
            changed = experiment[0] == "open" or (
                close_experiment_cap and cap[0] == "open"
            )
            conn.execute(
                "UPDATE benchmark_spend_experiments SET status = 'closed' "
                "WHERE experiment_id = ?",
                (experiment_id,),
            )
            if close_experiment_cap:
                conn.execute(
                    "UPDATE spend_caps SET status = 'closed' WHERE cap_id = ?",
                    (spend_cap_id,),
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        if benchmark_spend_ledger_id() != ledger_id:
            raise ValueError(
                "canonical benchmark spend ledger changed while closing experiment"
            )
        return changed


def close_benchmark_spend_cap(spend_cap_id: str) -> bool:
    """Close a shared campaign cap after every route experiment has ended."""
    if not isinstance(spend_cap_id, str) or not _RUN_TAG_RE.fullmatch(spend_cap_id):
        raise ValueError("spend_cap_id must be a short stable identifier")
    ledger_id = benchmark_spend_ledger_id()
    if ledger_id is None:
        raise ValueError("canonical benchmark spend ledger is missing or invalid")
    path = DEFAULT_BENCHMARK_SPEND_DB.expanduser().resolve()
    with _benchmark_spend_cap_lock(spend_cap_id):
        store = DeliveryStore(path)
        changed = store.close_spend_cap(spend_cap_id)
        if benchmark_spend_ledger_id() != ledger_id:
            raise ValueError(
                "canonical benchmark spend ledger changed while closing spend cap"
            )
        return changed


class BenchmarkSpend:
    """Durable per-PR reservations under one shared experiment spend cap."""

    def __init__(
        self,
        *,
        experiment_id: str,
        experiment_budget_usd,
        spend_cap_id: str | None = None,
        run_tag: str,
        review_budget_usd,
        max_completion_tokens: int,
        max_rpc_cost_usd=None,
        manifest_entries: list[dict],
        settings: Settings,
        budget_manifest_sha256: str | None = None,
    ) -> None:
        if not isinstance(run_tag, str) or not _RUN_TAG_RE.fullmatch(run_tag):
            raise ValueError("run_tag must be a short stable artifact-safe identifier")
        if not isinstance(experiment_id, str) or not _RUN_TAG_RE.fullmatch(experiment_id):
            raise ValueError("experiment_id must be a short stable identifier")
        if spend_cap_id is not None and (
            not isinstance(spend_cap_id, str) or not _RUN_TAG_RE.fullmatch(spend_cap_id)
        ):
            raise ValueError("spend_cap_id must be a short stable identifier")
        spend_cap_id = spend_cap_id or experiment_id
        if budget_manifest_sha256 is not None and (
            not isinstance(budget_manifest_sha256, str)
            or not _SHA256_RE.fullmatch(budget_manifest_sha256)
        ):
            raise ValueError("budget_manifest_sha256 must be 64 lowercase hex characters")
        if spend_cap_id != experiment_id and budget_manifest_sha256 is None:
            raise ValueError(
                "shared campaign-cap route runs require expected_budget_manifest_sha256"
            )
        prompt_version = f"eval-{run_tag}"
        if len(prompt_version) > 64:
            raise ValueError("run_tag is too long for a spend-ledger prompt version")
        if isinstance(review_budget_usd, bool):
            raise ValueError("review_budget_usd must be a finite positive amount")
        try:
            review_budget = Decimal(str(review_budget_usd))
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise ValueError("review_budget_usd must be a finite positive amount") from exc
        if not review_budget.is_finite() or review_budget <= 0:
            raise ValueError("review_budget_usd must be a finite positive amount")
        if max_rpc_cost_usd is None:
            max_rpc_cost = None
        else:
            if isinstance(max_rpc_cost_usd, bool):
                raise ValueError("max_rpc_cost_usd must be a finite positive amount")
            try:
                max_rpc_cost = Decimal(str(max_rpc_cost_usd))
            except (InvalidOperation, TypeError, ValueError) as exc:
                raise ValueError(
                    "max_rpc_cost_usd must be a finite positive amount"
                ) from exc
            if not max_rpc_cost.is_finite() or max_rpc_cost <= 0:
                raise ValueError("max_rpc_cost_usd must be a finite positive amount")
        if spend_cap_id != experiment_id and max_rpc_cost is None:
            raise ValueError(
                "shared campaign-cap route runs require max_rpc_cost_usd"
            )
        if isinstance(experiment_budget_usd, bool):
            raise ValueError("experiment_budget_usd must be a finite positive amount")
        try:
            experiment_budget = Decimal(str(experiment_budget_usd))
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise ValueError(
                "experiment_budget_usd must be a finite positive amount"
            ) from exc
        if not experiment_budget.is_finite() or experiment_budget <= 0:
            raise ValueError("experiment_budget_usd must be a finite positive amount")
        if (
            isinstance(max_completion_tokens, bool)
            or not isinstance(max_completion_tokens, int)
            or max_completion_tokens <= 0
        ):
            raise ValueError("max_completion_tokens must be a positive integer")
        if len(settings.routes) != 1:
            raise ValueError("benchmark settings must pin exactly one provider")
        route = settings.routes[0]
        provider_label = _benchmark_provider_label(route)
        if providers.is_openrouter(route.base_url):
            price_policy_id, _ = providers.openrouter_attestation_identity()
        else:
            price_policy_id = providers.direct_cost_bounds(
                route.provider,
                route.base_url,
                route.model,
                [{"role": "user", "content": ""}],
            ).price_policy_id
        temperature = providers.chat_temperature_for_request(
            route.provider, route.base_url, settings.model, settings.reasoning
        )
        keys = _manifest_keys(manifest_entries, "budget manifest")
        self.expected_refs = _manifest_refs(manifest_entries, "budget manifest")
        self.allowed_keys = frozenset(keys)
        delivery_db = (
            Path(__file__).resolve().parents[1] / "data" / "delivery.sqlite3"
        )
        self.ledger_path = DEFAULT_BENCHMARK_SPEND_DB.expanduser().resolve()
        if self.ledger_path == delivery_db.resolve():
            raise ValueError("benchmark spend DB must be isolated from delivery storage")
        self.ledger_id = _ensure_benchmark_spend_ledger()
        self.store = DeliveryStore(self.ledger_path)
        self.experiment_id = experiment_id
        self.spend_cap_id = spend_cap_id
        self.experiment_budget_usd = experiment_budget
        self.run_tag = run_tag
        self.prompt_version = prompt_version
        self.review_budget_usd = review_budget
        self.max_completion_tokens = max_completion_tokens
        self.max_rpc_cost_usd = max_rpc_cost
        self.budget_manifest_sha256 = budget_manifest_sha256
        self.settings = settings
        self.provider_label = provider_label
        self.price_policy_id = price_policy_id
        self.total_ceiling_usd = experiment_budget
        self.store.register_spend_cap(self.spend_cap_id, experiment_budget)
        experiment_scope = {
            "experiment_id": experiment_id,
            "spend_ledger_id": self.ledger_id,
            "manifest": [
                {
                    "repo": repo,
                    "number": number,
                    "base_sha": refs[0],
                    "head_sha": refs[1],
                }
                for (repo, number), refs in sorted(self.expected_refs.items())
            ],
            "total_budget_usd": format(experiment_budget.normalize(), "f"),
            # Keep every shared scoring/serving setting fixed across arms;
            # repo_context is the sole deliberate per-arm difference and is
            # therefore excluded from this experiment-level identity.
            "model": settings.model,
            "route": {
                "provider": settings.routes[0].provider,
                "base_url": settings.routes[0].base_url,
                "models": list(settings.routes[0].models),
                "allowed_providers": list(settings.routes[0].allowed_providers),
            },
            "pricing_policy_id": price_policy_id,
            "base_url": settings.base_url,
            "prompt_version": PROMPT_VERSION,
            "reasoning": settings.reasoning,
            "temperature": temperature,
            "min_confidence": settings.min_confidence,
            "allow_nits": settings.allow_nits,
            "max_blended_rate": settings.max_blended_rate,
            "timeout_s": settings.timeout_s,
            "batch_wait_s": settings.batch_wait_s,
            "max_completion_tokens": max_completion_tokens,
            "review_budget_usd": format(review_budget.normalize(), "f"),
        }
        if max_rpc_cost is not None:
            experiment_scope["max_rpc_cost_usd"] = format(max_rpc_cost.normalize(), "f")
        if self.spend_cap_id != self.experiment_id:
            experiment_scope["spend_cap_id"] = self.spend_cap_id
        if self.budget_manifest_sha256 is not None:
            experiment_scope["budget_manifest_sha256"] = self.budget_manifest_sha256
        experiment_scope_sha256 = hashlib.sha256(
            json.dumps(
                experiment_scope, sort_keys=True, separators=(",", ":")
            ).encode()
        ).hexdigest()
        scope = {
            "run_tag": run_tag,
            "experiment_id": self.experiment_id,
            "spend_ledger_id": self.ledger_id,
            "manifest": [
                {
                    "repo": repo,
                    "number": number,
                    "base_sha": refs[0],
                    "head_sha": refs[1],
                }
                for (repo, number), refs in sorted(self.expected_refs.items())
            ],
            "review_budget_usd": str(review_budget),
            "max_completion_tokens": max_completion_tokens,
            "model": settings.model,
            "base_url": settings.base_url,
            "max_blended_rate": settings.max_blended_rate,
            "timeout_s": settings.timeout_s,
            "prompt_version": PROMPT_VERSION,
            "reasoning": settings.reasoning,
            "temperature": temperature,
            "min_confidence": settings.min_confidence,
            "allow_nits": settings.allow_nits,
            "repo_context": settings.repo_context,
            "provider_only": provider_label,
            "pricing_policy_id": price_policy_id,
        }
        if max_rpc_cost is not None:
            scope["max_rpc_cost_usd"] = format(max_rpc_cost.normalize(), "f")
        if self.spend_cap_id != self.experiment_id:
            scope["spend_cap_id"] = self.spend_cap_id
        if self.budget_manifest_sha256 is not None:
            scope["budget_manifest_sha256"] = self.budget_manifest_sha256
        self.run_scope_json = json.dumps(
            scope, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
        self.run_scope_sha256 = hashlib.sha256(
            self.run_scope_json.encode()
        ).hexdigest()
        self.run_identity = {
            "run_tag": run_tag,
            "scope_sha256": self.run_scope_sha256,
            "repo_context": settings.repo_context,
            "ledger_id": self.ledger_id,
        }
        if self.spend_cap_id != self.experiment_id:
            self.run_identity["spend_cap_id"] = self.spend_cap_id
        if self.budget_manifest_sha256 is not None:
            self.run_identity["budget_manifest_sha256"] = self.budget_manifest_sha256
        self._register_scope(
            self.run_scope_sha256, experiment_scope_sha256, self.run_scope_json
        )

    def _register_scope(
        self,
        scope_sha256: str,
        experiment_scope_sha256: str,
        scope_json: str,
    ) -> None:
        conn = sqlite3.connect(self.store.path, timeout=10.0)
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA busy_timeout=10000")
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS benchmark_spend_scopes "
                "(run_tag TEXT PRIMARY KEY, scope_sha256 TEXT NOT NULL, "
                "scope_json TEXT)"
            )
            scope_columns = {
                row[1]
                for row in conn.execute("PRAGMA table_info(benchmark_spend_scopes)")
            }
            if "scope_json" not in scope_columns:
                conn.execute(
                    "ALTER TABLE benchmark_spend_scopes ADD COLUMN scope_json TEXT"
                )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS benchmark_spend_items "
                "(run_tag TEXT NOT NULL REFERENCES benchmark_spend_scopes(run_tag), "
                "repo TEXT NOT NULL, number INTEGER NOT NULL, "
                "PRIMARY KEY (run_tag, repo, number))"
            )
            _ensure_benchmark_experiment_table(conn)
            conn.execute(
                "CREATE TABLE IF NOT EXISTS benchmark_spend_experiment_items "
                "(experiment_id TEXT NOT NULL REFERENCES benchmark_spend_experiments(experiment_id), "
                "repo TEXT NOT NULL, number INTEGER NOT NULL, "
                "PRIMARY KEY (experiment_id, repo, number))"
            )
            experiment = conn.execute(
                "SELECT scope_sha256, status FROM benchmark_spend_experiments "
                "WHERE experiment_id = ?",
                (self.experiment_id,),
            ).fetchone()
            if experiment is not None:
                if experiment[1] != "open":
                    raise ValueError(
                        f"benchmark experiment {self.experiment_id!r} is closed"
                    )
                experiment_keys = frozenset(
                    conn.execute(
                        "SELECT repo, number FROM benchmark_spend_experiment_items "
                        "WHERE experiment_id = ?",
                        (self.experiment_id,),
                    ).fetchall()
                )
                if (
                    experiment[0] != experiment_scope_sha256
                    or experiment_keys != self.allowed_keys
                ):
                    raise ValueError(
                        "benchmark experiment scope does not match this experiment id"
                    )
            else:
                conn.execute(
                    "INSERT INTO benchmark_spend_experiments "
                    "(experiment_id, scope_sha256, status) VALUES (?, ?, 'open')",
                    (self.experiment_id, experiment_scope_sha256),
                )
                conn.executemany(
                    "INSERT INTO benchmark_spend_experiment_items VALUES (?, ?, ?)",
                    [
                        (self.experiment_id, repo, number)
                        for repo, number in self.allowed_keys
                    ],
                )
            prior_cap = conn.execute(
                "SELECT spend_cap_id FROM benchmark_spend_experiment_caps "
                "WHERE experiment_id = ?",
                (self.experiment_id,),
            ).fetchone()
            if prior_cap is None:
                if experiment is not None and self.spend_cap_id != self.experiment_id:
                    raise ValueError(
                        "legacy experiment cannot be attached to a shared spend cap"
                    )
                conn.execute(
                    "INSERT INTO benchmark_spend_experiment_caps VALUES (?, ?)",
                    (self.experiment_id, self.spend_cap_id),
                )
            elif prior_cap[0] != self.spend_cap_id:
                raise ValueError("benchmark experiment spend cap does not match")
            prior_manifest = conn.execute(
                "SELECT budget_manifest_sha256 FROM benchmark_spend_cap_manifests "
                "WHERE spend_cap_id = ?",
                (self.spend_cap_id,),
            ).fetchone()
            if self.budget_manifest_sha256 is None:
                if prior_manifest is not None:
                    raise ValueError("campaign cap requires its budget manifest digest")
            elif prior_manifest is None:
                prior_experiments = conn.execute(
                    "SELECT 1 FROM benchmark_spend_experiment_caps "
                    "WHERE spend_cap_id = ? AND experiment_id <> ? LIMIT 1",
                    (self.spend_cap_id, self.experiment_id),
                ).fetchone()
                if prior_experiments is not None:
                    raise ValueError(
                        "cannot bind campaign cap after an unbound experiment"
                    )
                conn.execute(
                    "INSERT INTO benchmark_spend_cap_manifests VALUES (?, ?)",
                    (self.spend_cap_id, self.budget_manifest_sha256),
                )
            elif prior_manifest[0] != self.budget_manifest_sha256:
                raise ValueError("campaign cap budget manifest does not match")
            prior = conn.execute(
                "SELECT scope_sha256, scope_json FROM benchmark_spend_scopes "
                "WHERE run_tag = ?",
                (self.run_tag,),
            ).fetchone()
            if prior is not None:
                stored_keys = frozenset(
                    conn.execute(
                        "SELECT repo, number FROM benchmark_spend_items WHERE run_tag = ?",
                        (self.run_tag,),
                    ).fetchall()
                )
                if prior[0] != scope_sha256 or stored_keys != self.allowed_keys:
                    raise ValueError(
                        "benchmark spend scope does not match this run tag; "
                        "use the original manifest/settings or a new authorized run tag"
                    )
                if prior[1] is None:
                    conn.execute(
                        "UPDATE benchmark_spend_scopes SET scope_json = ? "
                        "WHERE run_tag = ? AND scope_json IS NULL",
                        (scope_json, self.run_tag),
                    )
                elif prior[1] != scope_json:
                    raise ValueError(
                        "persisted benchmark run scope payload does not match"
                    )
            else:
                conn.execute(
                    "INSERT INTO benchmark_spend_scopes "
                    "(run_tag, scope_sha256, scope_json) VALUES (?, ?, ?)",
                    (self.run_tag, scope_sha256, scope_json),
                )
                conn.executemany(
                    "INSERT INTO benchmark_spend_items VALUES (?, ?, ?)",
                    [(self.run_tag, repo, number) for repo, number in self.allowed_keys],
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def for_pr(self, repo: str, number: int, pr: dict) -> ReviewBudget:
        if (repo, number) not in self.allowed_keys:
            raise ValueError(f"PR {repo}#{number} is outside the frozen budget manifest")
        base_sha, head_sha = pr.get("base_sha"), pr.get("head_sha")
        if not isinstance(base_sha, str) or not _SHA_RE.fullmatch(base_sha):
            raise ValueError("benchmark budget requires a valid PR base SHA")
        if not isinstance(head_sha, str) or not _SHA_RE.fullmatch(head_sha):
            raise ValueError("benchmark budget requires a valid PR head SHA")
        if (base_sha, head_sha) != self.expected_refs[(repo, number)]:
            raise ValueError(
                f"PR {repo}#{number} source refs differ from the frozen benchmark manifest"
            )
        scope = f"{self.run_tag}\0{repo}\0{number}"
        delivery_id = "eval-" + hashlib.sha256(scope.encode()).hexdigest()[:40]
        payload = {
            "run_tag": self.run_tag,
            "repo": repo,
            "number": number,
            "base_sha": base_sha,
            "head_sha": head_sha,
            "model": self.settings.model,
            "base_url": self.settings.base_url,
            "max_blended_rate": self.settings.max_blended_rate,
            "timeout_s": self.settings.timeout_s,
            "prompt_version": PROMPT_VERSION,
            "reasoning": self.settings.reasoning,
            "min_confidence": self.settings.min_confidence,
            "repo_context": self.settings.repo_context,
            "provider_only": self.provider_label,
            "max_completion_tokens": self.max_completion_tokens,
            "review_budget_usd": str(self.review_budget_usd),
            "pass_mode": self.settings.pass_mode,
        }
        if self.budget_manifest_sha256 is not None:
            payload["budget_manifest_sha256"] = self.budget_manifest_sha256
        if self.max_rpc_cost_usd is not None:
            payload["max_rpc_cost_usd"] = format(
                self.max_rpc_cost_usd.normalize(), "f"
            )
        payload_sha256 = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        job = self.store.enqueue_review(
            delivery_id=delivery_id,
            payload_sha256=payload_sha256,
            repo=repo,
            number=number,
            head_sha=head_sha,
            installation_id=_EVALUATION_INSTALLATION_ID,
            prompt_version=self.prompt_version,
        )
        self.store.set_review_budget(
            job.job_id,
            self.review_budget_usd,
            spend_cap_id=self.spend_cap_id,
            benchmark_experiment_id=self.experiment_id,
        )
        return ReviewBudget(
            ledger=self.store,
            job_id=job.job_id,
            max_completion_tokens=self.max_completion_tokens,
            max_rpc_cost_usd=self.max_rpc_cost_usd,
        )

    def attestation(self, budget: ReviewBudget) -> dict | None:
        attempts = self.store.spend_attempts(budget.job_id)
        if not attempts:
            return None
        attempt = attempts[-1]
        details = attempt["details"]
        state = self.store.spend_state(budget.job_id)
        result = {
            "job_id": budget.job_id,
            "attempt_id": attempt["attempt_id"],
            "attempt_state": attempt["state"],
            "attempt_reserved_usd": attempt["reserved_usd"],
            "attempt_charged_usd": attempt["actual_usd"],
            "limit_usd": state["limit_usd"],
            "charged_usd": state["charged_usd"],
            "reserved_usd": state["reserved_usd"],
            "requested_model": details.get("requested_model"),
            "served_model": details.get("model"),
            "provider": details.get("provider"),
            "quantization": details.get("quantization"),
            "price_policy_id": details.get("price_policy_id"),
            "cost_basis": details.get("cost_basis"),
            "prompt_tokens": details.get("prompt_tokens"),
            "completion_tokens": details.get("completion_tokens"),
            "attestation_valid": details.get("attestation_valid") is True,
            "experiment_id": self.experiment_id,
            "spend_cap_id": self.spend_cap_id,
            "spend_ledger_id": self.ledger_id,
            "experiment_spend": self.store.spend_cap_state(self.spend_cap_id),
        }
        if self.budget_manifest_sha256 is not None:
            result["budget_manifest_sha256"] = self.budget_manifest_sha256
        if self.max_rpc_cost_usd is not None:
            result["max_rpc_cost_usd"] = format(
                self.max_rpc_cost_usd.normalize(), "f"
            )
        return result


def _is_bot(login: str) -> bool:
    return login in BOT_LOGINS or login.endswith("[bot]")


def _comment_dict(c) -> dict:
    return {"path": c.path, "line": c.line, "severity": c.severity,
            "category": c.category, "title": c.title, "body": c.body,
            "confidence": c.confidence}


def _is_complete_spend_attestation(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    required_text = (
        "job_id", "attempt_id", "experiment_id", "spend_cap_id", "spend_ledger_id",
        "requested_model", "served_model", "provider", "quantization", "attempt_state",
        "limit_usd", "charged_usd", "reserved_usd", "attempt_reserved_usd",
        "attempt_charged_usd",
    )
    if (
        value.get("attestation_valid") is not True
        or value.get("attempt_state") != "settled"
        or any(
            not isinstance(value.get(key), str) or not value[key].strip()
            for key in required_text
        )
        or not _SHA256_RE.fullmatch(value["spend_ledger_id"])
        or not isinstance(value.get("experiment_spend"), dict)
        or "price_policy_id" not in value
        or "cost_basis" not in value
    ):
        return False
    experiment_spend = value["experiment_spend"]
    if (
        any(
            not isinstance(experiment_spend.get(key), str)
            for key in ("limit_usd", "charged_usd", "reserved_usd")
        )
        or any(
            not isinstance(experiment_spend.get(key), bool)
            for key in ("blocked", "closed")
        )
    ):
        return False
    amounts = (
        value["limit_usd"],
        value["charged_usd"],
        value["reserved_usd"],
        value["attempt_reserved_usd"],
        value["attempt_charged_usd"],
        experiment_spend["limit_usd"],
        experiment_spend["charged_usd"],
        experiment_spend["reserved_usd"],
    )
    for amount in amounts:
        try:
            parsed = Decimal(amount)
        except (InvalidOperation, TypeError, ValueError):
            return False
        if not parsed.is_finite() or parsed < 0:
            return False
    for key in ("prompt_tokens", "completion_tokens"):
        token_count = value.get(key)
        if isinstance(token_count, bool) or not isinstance(token_count, int) or token_count < 0:
            return False
    return True


def _is_complete_metrics(value: object, record: dict) -> bool:
    return value == record.get("metrics") and is_complete_success_record(
        {**record, "metrics": value}, verify_matcher=True
    )



def _open_regular_file_nofollow(path: Path, flags: int, mode: str):
    nofollow = getattr(os, "O_NOFOLLOW", None)
    if nofollow is None:
        raise OSError("safe benchmark artifact access requires O_NOFOLLOW")
    try:
        fd = os.open(path, flags | nofollow, 0o666)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise ValueError(f"benchmark artifact path must not be a symlink: {path}") from exc
        raise
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError(f"benchmark artifact path must be a regular file: {path}")
        if "b" in mode:
            output = os.fdopen(fd, mode)
        else:
            output = os.fdopen(fd, mode, encoding="utf-8")
        fd = -1
        return output
    finally:
        if fd >= 0:
            os.close(fd)


def load_done(
    path: Path, *, expected_run: dict | None = None
) -> set[tuple[str, int]]:
    path = Path(path).expanduser()
    if path.is_symlink():
        raise ValueError(f"benchmark result artifact must not be a symlink: {path}")
    try:
        with _open_regular_file_nofollow(path, os.O_RDONLY, "rb") as source:
            content = source.read().decode("utf-8")
    except FileNotFoundError:
        return set()
    done = set()
    for line_number, line in enumerate(content.splitlines(), 1):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"existing result artifact {path} has invalid JSONL at line {line_number}"
            ) from exc
        if (
            not isinstance(rec, dict)
            or not isinstance(rec.get("repo"), str)
            or not rec["repo"].strip()
            or isinstance(rec.get("number"), bool)
            or not isinstance(rec.get("number"), int)
            or rec["number"] <= 0
            or not isinstance(rec.get("status"), str)
            or not rec["status"].strip()
        ):
            raise ValueError(
                f"existing result artifact {path} has invalid result record at line {line_number}"
            )
        status = rec["status"]
        if status == "error":
            complete = isinstance(rec.get("error"), str) and bool(rec["error"].strip())
        elif status == "no-ground-truth":
            complete = (
                all(
                    isinstance(rec.get(field), str) and _SHA_RE.fullmatch(rec[field])
                    for field in ("repo_base_sha", "repo_head_sha")
                )
                and isinstance(rec.get("engine_comments"), list)
                and _is_complete_spend_attestation(rec.get("spend_attestation"))
            )
        elif status == "ok":
            complete = (
                all(
                    isinstance(rec.get(field), str) and _SHA_RE.fullmatch(rec[field])
                    for field in ("repo_base_sha", "repo_head_sha")
                )
                and isinstance(rec.get("engine_comments"), list)
                and isinstance(rec.get("matched"), list)
                and isinstance(rec.get("gt_issues"), list)
                and _is_complete_metrics(rec.get("metrics"), rec)
                and _is_complete_spend_attestation(rec.get("spend_attestation"))
            )
        else:
            complete = False
        if not complete:
            raise ValueError(
                f"existing result artifact {path} has incomplete status={status} "
                f"result at line {line_number}"
            )
        if expected_run is not None and rec.get("benchmark_run") != expected_run:
            raise ValueError(
                f"existing result artifact {path} has a different artifact scope; "
                "use a fresh output path"
            )
        if status in {"ok", "no-ground-truth"} and "benchmark_run" in rec:
            spend_error = run_bound_spend_error(
                rec, expected_run=expected_run
            )
            if spend_error is not None:
                raise ValueError(
                    f"existing result artifact {path} has invalid persisted spend "
                    f"evidence at line {line_number}: {spend_error}"
                )
        done.add((rec["repo"], rec["number"]))
    return done


def _ensure_jsonl_append_boundary(path: Path) -> None:
    """Separate a parsed, valid unterminated final record before appending."""
    try:
        source = _open_regular_file_nofollow(path, os.O_RDONLY, "rb")
    except FileNotFoundError:
        return
    with source:
        source.seek(0, os.SEEK_END)
        size = source.tell()
        if size == 0:
            return
        source.seek(-1, os.SEEK_END)
        if source.read(1) == b"\n":
            return
    with _open_regular_file_nofollow(path, os.O_WRONLY | os.O_APPEND, "ab") as output:
        output.write(b"\n")
        output.flush()
        os.fsync(output.fileno())


def load_manifest_snapshot(path: Path) -> tuple[list[dict], str]:
    """Parse and hash one immutable byte snapshot of a manifest file."""
    content = Path(path).read_bytes()
    entries = [
        json.loads(line)
        for line in content.decode("utf-8").splitlines()
        if line.strip()
    ]
    return entries, hashlib.sha256(content).hexdigest()


def load_manifest(path: Path) -> list[dict]:
    return load_manifest_snapshot(path)[0]


def _manifest_keys(entries: list[dict], label: str) -> list[tuple[str, int]]:
    keys: list[tuple[str, int]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError(f"{label} entries must be JSON objects")
        repo, number = entry.get("repo"), entry.get("number")
        if (
            not isinstance(repo, str)
            or not repo.strip()
            or repo != repo.strip()
            or isinstance(number, bool)
            or not isinstance(number, int)
            or number <= 0
        ):
            raise ValueError(
                f"{label} entries require a repo and positive integer PR number"
            )
        keys.append((repo, number))
    if len(keys) != len(set(keys)):
        raise ValueError(f"{label} contains duplicate repo/PR keys")
    return keys


def _manifest_refs(
    entries: list[dict], label: str
) -> dict[tuple[str, int], tuple[str, str]]:
    keys = _manifest_keys(entries, label)
    refs = {}
    for entry, key in zip(entries, keys, strict=True):
        base_sha, head_sha = entry.get("base_sha"), entry.get("head_sha")
        if (
            not isinstance(base_sha, str)
            or not _SHA_RE.fullmatch(base_sha)
            or not isinstance(head_sha, str)
            or not _SHA_RE.fullmatch(head_sha)
        ):
            raise ValueError(
                f"{label} entry {key[0]}#{key[1]} requires exact 40/64-character base/head SHAs"
            )
        refs[key] = (base_sha, head_sha)
    return refs


def _persisted_spend_attempt_error(
    spend_store: DeliveryStore,
    record: dict,
    run_identity: dict,
    attestation: dict,
    spend_cap_id: str,
) -> str | None:
    job_id = attestation.get("job_id")
    attempt_id = attestation.get("attempt_id")
    if not isinstance(job_id, str) or not job_id or not isinstance(attempt_id, str) or not attempt_id:
        return "lacks durable spend job/attempt identity"
    try:
        job_identity = spend_store.spend_job_identity(job_id)
        attempts = spend_store.spend_attempts(job_id)
        state = spend_store.spend_state(job_id)
    except (KeyError, OSError, sqlite3.Error, ValueError) as exc:
        return f"cannot read persisted spend attempt: {exc}"
    matching_attempts = [attempt for attempt in attempts if attempt["attempt_id"] == attempt_id]
    if len(matching_attempts) != 1:
        return "spend attestation does not identify one persisted attempt"
    attempt = matching_attempts[0]
    if attempt["state"] != "settled" or attestation.get("attempt_state") != "settled":
        return "spend attestation is not backed by a settled RPC"
    if job_identity["spend_cap_id"] != spend_cap_id:
        return "spend job is not bound to the declared campaign cap"
    if (
        job_identity["repo"] != record.get("repo")
        or job_identity["number"] != record.get("number")
        or job_identity["head_sha"] != record.get("repo_head_sha")
        or job_identity["prompt_version"] != f"eval-{run_identity['run_tag']}"
    ):
        return "spend job identity differs from the result record/run"
    details = attempt["details"]
    if details.get("attestation_valid") is not True:
        return "persisted RPC lacks a valid serving attestation"
    for artifact_key, persisted_key in (
        ("requested_model", "requested_model"),
        ("served_model", "model"),
        ("provider", "provider"),
        ("quantization", "quantization"),
        ("price_policy_id", "price_policy_id"),
        ("cost_basis", "cost_basis"),
        ("prompt_tokens", "prompt_tokens"),
        ("completion_tokens", "completion_tokens"),
    ):
        if attestation.get(artifact_key) != details.get(persisted_key):
            return f"spend attestation {artifact_key} differs from persisted RPC evidence"
    if (
        attestation.get("attempt_reserved_usd") != attempt["reserved_usd"]
        or attestation.get("attempt_charged_usd") != attempt["actual_usd"]
        or attempt["actual_usd"] is None
    ):
        return "spend attestation charge differs from persisted RPC settlement"
    try:
        if Decimal(details["actual_cost_usd"]) != Decimal(attempt["actual_usd"]):
            return "persisted RPC charge differs from settlement details"
    except (KeyError, InvalidOperation, TypeError, ValueError):
        return "persisted RPC has invalid actual-cost evidence"
    for key in ("limit_usd", "charged_usd", "reserved_usd"):
        if attestation.get(key) != state[key]:
            return f"spend attestation {key} differs from persisted review spend"
    return None


def run_bound_spend_error(
    record: dict,
    *,
    spend_store: DeliveryStore | None = None,
    expected_run: dict | None = None,
) -> str | None:
    """Verify a run-bound row against its immutable scope and settled ledger."""
    run_identity = record.get("benchmark_run")
    if not isinstance(run_identity, dict) or not _is_benchmark_run_identity(run_identity):
        return "has invalid benchmark run identity"
    if expected_run is not None and run_identity != expected_run:
        return "belongs to a different benchmark run scope"
    attestation = record.get("spend_attestation")
    if not isinstance(attestation, dict) or not _is_complete_spend_attestation(attestation):
        return "lacks a complete settled spend attestation"
    ledger_id = benchmark_spend_ledger_id()
    if (
        ledger_id is None
        or run_identity["ledger_id"] != ledger_id
        or attestation["spend_ledger_id"] != ledger_id
    ):
        return "does not match the canonical benchmark spend ledger"
    try:
        persisted_scope = _persisted_benchmark_run_scope(run_identity["run_tag"])
        if (
            persisted_scope is None
            or persisted_scope["scope_sha256"] != run_identity["scope_sha256"]
        ):
            return "does not match a persisted benchmark run scope"
        scope = persisted_scope["scope"]
        experiment_id = attestation["experiment_id"]
        identity_cap_id = run_identity.get("spend_cap_id", experiment_id)
        declared_cap_id = attestation["spend_cap_id"]
        manifest_sha256 = run_identity.get("budget_manifest_sha256")
        if (
            scope.get("run_tag") != run_identity["run_tag"]
            or scope.get("experiment_id") != experiment_id
            or scope.get("spend_ledger_id") != ledger_id
            or scope.get("repo_context") is not run_identity["repo_context"]
            or scope.get("spend_cap_id", experiment_id) != identity_cap_id
            or scope.get("budget_manifest_sha256") != manifest_sha256
            or attestation.get("budget_manifest_sha256") != manifest_sha256
        ):
            return "spend/run metadata differs from its persisted scope"
        if declared_cap_id != identity_cap_id:
            return "spend attestation cap differs from its run identity"
        manifest = scope.get("manifest")
        if not isinstance(manifest, list) or not any(
            isinstance(item, dict)
            and item.get("repo") == record.get("repo")
            and item.get("number") == record.get("number")
            and item.get("base_sha") == record.get("repo_base_sha")
            and item.get("head_sha") == record.get("repo_head_sha")
            for item in manifest
        ):
            return "source refs differ from the persisted run manifest"
        mapped_cap_id = _persisted_experiment_spend_cap_id(experiment_id)
        if (
            (mapped_cap_id is None and declared_cap_id != experiment_id)
            or (mapped_cap_id is not None and mapped_cap_id != declared_cap_id)
        ):
            return "route experiment is not mapped to the declared spend cap"
        if declared_cap_id != experiment_id and manifest_sha256 is None:
            return "shared campaign attestation lacks its manifest digest"
        persisted_manifest_sha256 = _persisted_spend_cap_manifest_sha256(
            declared_cap_id
        )
        if persisted_manifest_sha256 != manifest_sha256:
            return "spend cap manifest binding differs from the run identity"
        if spend_store is None:
            spend_store = DeliveryStore(
                DEFAULT_BENCHMARK_SPEND_DB.expanduser().resolve(), read_only=True
            )
        cap_state = spend_store.spend_cap_state(declared_cap_id)
        experiment_spend = attestation["experiment_spend"]
        if cap_state.get("limit_usd") != experiment_spend.get("limit_usd"):
            return "attested spend cap limit differs from the persisted cap"
        return _persisted_spend_attempt_error(
            spend_store,
            record,
            run_identity,
            attestation,
            declared_cap_id,
        )
    except (KeyError, OSError, sqlite3.Error, TypeError, ValueError) as exc:
        return f"cannot validate persisted spend evidence: {exc}"


def _write_jsonl_atomic(path: str | Path, records: list[dict]) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.is_symlink():
        raise FileExistsError(f"refusing to overwrite symlink artifact: {destination}")
    if destination.exists():
        raise FileExistsError(f"refusing to overwrite existing artifact: {destination}")
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=destination.parent,
            prefix=f".{destination.name}.",
            suffix=".tmp",
            delete=False,
        ) as output:
            temp_path = Path(output.name)
            for record in records:
                output.write(
                    json.dumps(record, sort_keys=True, allow_nan=False) + "\n"
                )
            output.flush()
            os.fsync(output.fileno())
        os.link(temp_path, destination)
        temp_path.unlink()
    except Exception:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
        raise


def pin_manifest(
    manifest_path: str | Path,
    out_path: str | Path,
    *,
    workers: int = 4,
    corpus_identity_path: str | Path | None = None,
) -> int:
    """Freeze exact base/head refs for every PR before either model arm runs."""
    output_file = Path(out_path).expanduser()
    if output_file.is_symlink():
        raise FileExistsError(f"refusing to overwrite symlink artifact: {output_file}")
    if Path(manifest_path).resolve() == output_file.resolve():
        raise ValueError("pinned manifest must not overwrite its input")
    if output_file.exists():
        raise FileExistsError(f"refusing to overwrite existing artifact: {output_file}")
    if isinstance(workers, bool) or not isinstance(workers, int) or workers <= 0:
        raise ValueError("workers must be a positive integer")
    entries = load_manifest(Path(manifest_path))
    keys = _manifest_keys(entries, "pin manifest")
    if not keys:
        raise ValueError("pin manifest must not be empty")
    if corpus_identity_path is not None:
        validate_corpus_identity(keys, corpus_identity_path)
    refs_by_key = {}
    errors = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(fetch_pr, repo, number): (repo, number)
            for repo, number in keys
        }
        for future in as_completed(futures):
            key = futures[future]
            try:
                pr = future.result()
                base_sha, head_sha = pr.get("base_sha"), pr.get("head_sha")
                if (
                    not isinstance(base_sha, str)
                    or not _SHA_RE.fullmatch(base_sha)
                    or not isinstance(head_sha, str)
                    or not _SHA_RE.fullmatch(head_sha)
                ):
                    raise ValueError("fetch returned invalid base/head SHA")
                refs_by_key[key] = (base_sha, head_sha)
            except Exception as exc:  # noqa: BLE001 — no incomplete pinned manifest
                errors.append(f"{key[0]}#{key[1]}: {type(exc).__name__}: {exc}")
    if errors:
        raise RuntimeError(
            "could not pin every manifest PR: " + "; ".join(errors[:10])
        )
    pinned = [
        {
            "repo": repo,
            "number": number,
            "base_sha": refs_by_key[(repo, number)][0],
            "head_sha": refs_by_key[(repo, number)][1],
        }
        for repo, number in keys
    ]
    _write_jsonl_atomic(out_path, pinned)
    return len(pinned)


def validate_current_refs(entries: list[dict], *, workers: int = 4) -> int:
    """Read-only check that every current PR still matches its frozen refs."""
    expected = _manifest_refs(entries, "source-ref preflight manifest")
    if not expected:
        raise ValueError("source-ref preflight manifest must not be empty")
    if isinstance(workers, bool) or not isinstance(workers, int) or workers <= 0:
        raise ValueError("source-ref preflight workers must be a positive integer")

    errors = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(fetch_pr_refs, repo, number): (repo, number)
            for repo, number in expected
        }
        for future in as_completed(futures):
            key = futures[future]
            try:
                current = future.result()
            except Exception as exc:  # noqa: BLE001 — diagnostics must not leak provider text
                errors.append(f"{key[0]}#{key[1]}: fetch_failed ({type(exc).__name__})")
                continue
            if (
                not isinstance(current, tuple)
                or len(current) != 2
                or any(not isinstance(sha, str) or not _SHA_RE.fullmatch(sha) for sha in current)
            ):
                errors.append(f"{key[0]}#{key[1]}: invalid_current_refs")
            elif current != expected[key]:
                errors.append(f"{key[0]}#{key[1]}: source_ref_mismatch")
    if errors:
        raise RuntimeError(
            "source ref preflight failed: " + "; ".join(sorted(errors)[:10])
        )
    return len(expected)


def write_error_manifest(results_path: str | Path, out_path: str | Path) -> int:
    """Write a fresh retry manifest containing only unique error PR keys."""
    if Path(results_path).resolve() == Path(out_path).resolve():
        raise ValueError("error manifest must not overwrite its source results")
    records = []
    seen = set()
    for line_number, line in enumerate(Path(results_path).read_text().splitlines(), 1):
        if not line.strip():
            continue
        record = json.loads(line)
        if not isinstance(record, dict):
            raise ValueError(f"{results_path}:{line_number} is not a JSON object")
        key = _manifest_keys([record], f"result at line {line_number}")[0]
        if key in seen:
            raise ValueError(f"{results_path}:{line_number} duplicates {key[0]}#{key[1]}")
        seen.add(key)
        if record.get("status") == "error":
            records.append({"repo": key[0], "number": key[1]})
    _write_jsonl_atomic(out_path, records)
    return len(records)


def merge_results(
    manifest_path: str | Path,
    input_paths: list[str | Path],
    out_path: str | Path,
) -> int:
    """Atomically merge raw/retry files into one successful exact-key artifact."""
    if not input_paths:
        raise ValueError("at least one result input is required")
    output = Path(out_path).resolve()
    protected = {Path(manifest_path).resolve(), *(Path(path).resolve() for path in input_paths)}
    if output in protected:
        raise ValueError("merged output must be a fresh path, distinct from inputs and manifest")
    manifest_entries = load_manifest(Path(manifest_path))
    manifest_refs = _manifest_refs(manifest_entries, "merge manifest")
    manifest_keys = list(manifest_refs)
    if not manifest_keys:
        raise ValueError("merge manifest must not be empty")
    expected = set(manifest_keys)
    candidates: dict[tuple[str, int], list[dict]] = {}
    expected_run_identity = None
    for source in input_paths:
        for line_number, line in enumerate(Path(source).read_text().splitlines(), 1):
            if not line.strip():
                continue
            record = json.loads(line)
            if not isinstance(record, dict):
                raise ValueError(f"{source}:{line_number} is not a JSON object")
            key = _manifest_keys([record], f"result at {source}:{line_number}")[0]
            if key not in expected:
                raise ValueError(f"{source}:{line_number} contains unknown PR {key[0]}#{key[1]}")
            run_identity = record.get("benchmark_run")
            if not _is_benchmark_run_identity(run_identity):
                raise ValueError(
                    f"{source}:{line_number} lacks valid benchmark run identity"
                )
            if expected_run_identity is None:
                expected_run_identity = run_identity
            elif run_identity != expected_run_identity:
                raise ValueError(
                    f"{source}:{line_number} belongs to a different benchmark run scope"
                )
            candidates.setdefault(key, []).append(record)
    missing = expected - set(candidates)
    if missing:
        raise ValueError(f"merge is missing manifest PRs: {sorted(missing)[:5]!r}")
    merged = []
    for key in manifest_keys:
        rows = candidates[key]
        successes = [row for row in rows if row.get("status") == "ok"]
        invalid = [row for row in rows if row.get("status") not in {"ok", "error"}]
        if invalid:
            raise ValueError(f"{key[0]}#{key[1]} has a non-success, non-retryable status")
        if len(successes) > 1:
            raise ValueError(f"duplicate successful result for {key[0]}#{key[1]}")
        if not successes:
            raise ValueError(f"{key[0]}#{key[1]} has no successful result after retries")
        record = successes[0]
        if not is_complete_success_record(record, verify_matcher=True):
            raise ValueError(
                f"{key[0]}#{key[1]} has incomplete status=ok result "
                "or inconsistent matcher evidence"
            )
        spend_error = run_bound_spend_error(
            record, expected_run=expected_run_identity
        )
        if spend_error is not None:
            raise ValueError(
                f"{key[0]}#{key[1]} has invalid persisted spend evidence: "
                f"{spend_error}"
            )
        if (
            not isinstance(record.get("repo_base_sha"), str)
            or not _SHA_RE.fullmatch(record["repo_base_sha"])
            or not isinstance(record.get("repo_head_sha"), str)
            or not _SHA_RE.fullmatch(record["repo_head_sha"])
        ):
            raise ValueError(f"{key[0]}#{key[1]} lacks exact base/head SHA provenance")
        if (record["repo_base_sha"], record["repo_head_sha"]) != manifest_refs[key]:
            raise ValueError(
                f"{key[0]}#{key[1]} source refs differ from the frozen manifest"
            )
        merged.append(record)
    _write_jsonl_atomic(out_path, merged)
    return len(merged)


def _require_source_refs(pr: dict) -> None:
    if any(
        not isinstance(pr.get(key), str) or not pr[key].strip()
        for key in ("base_sha", "head_sha")
    ):
        raise ValueError("scoring requires both PR base and head SHAs")


def score_pr(pr: dict, comments: list[Comment], repo: str, number: int,
             model: str, min_confidence: float,
             reasoning: str | None) -> dict:
    """Ground-truth extraction + matching + metrics for one reviewed PR.

    Shared by process_one (live run) and eval.rescore (offline re-scoring
    of an existing results file) so the two cannot disagree about the GT
    filter, postable-line filter, hunk source, or record shape.
    """
    _require_source_refs(pr)
    issues = gt_review.all_issues(pr)
    comments, _ = filter_added_line_comments(list(comments), pr.get("files") or [])
    base = {"repo": repo, "number": number, "title": pr.get("title", ""),
            "model": model, "min_confidence": min_confidence,
            "reasoning": reasoning,
            "engine_comments": [_comment_dict(c) for c in comments]}
    base["repo_head_sha"] = pr["head_sha"]
    base["repo_base_sha"] = pr["base_sha"]
    if not issues:
        base["status"] = "no-ground-truth"
        return base
    pairs = match_all(comments, issues)
    matched_ids = {(i.pr, i.id) for _, i in pairs}
    per_pr, _ = evaluate({number: comments}, issues, [number])
    m = per_pr[0]
    base.update({
        "status": "ok",
        "gt_issues": [
            {"id": i.id, "kind": "line" if i.id.startswith("lc") else "body",
             "line": i.line,
             "severity": i.severity, "title": i.title, "description": i.description,
             "files": sorted(i.candidate_files),
             "matched": (i.pr, i.id) in matched_ids}
            for i in issues
        ],
        "matched": [{"comment": _comment_dict(c), "issue_id": i.id} for c, i in pairs],
        "metrics": {"engine_comments": m.engine_comments, "matched": m.matched,
                    "nits": m.nits, "gt_issues": m.gt_issues,
                    "matched_gt": m.matched_gt,
                    # A zero-comment PR has undefined per-PR precision; the
                    # settled convention (store aggregate, run-bound row
                    # validation) normalizes it to 0 so a written row is
                    # always a number in [0, 1] and resumable.
                    "precision": (
                        m.matched / m.engine_comments if m.engine_comments else 0.0
                    ),
                    "recall": m.recall},
    })
    return base


def process_one(
    entry: dict,
    settings: Settings,
    *,
    spend: BenchmarkSpend | None = None,
) -> dict:
    repo, number = entry["repo"], entry["number"]
    if getattr(settings, "repo_context", False):
        pr = fetch_pr(repo, number, include_context=True)
    else:
        pr = fetch_pr(repo, number)
    _require_source_refs(pr)
    pr["line_comments"] = [c for c in pr.get("line_comments", [])
                           if not _is_bot(c.get("user", ""))]
    pr["reviews"] = [r for r in pr.get("reviews", [])
                     if not _is_bot(r.get("user", ""))]
    budget = spend.for_pr(repo, number, pr) if spend is not None else None
    comments = (
        review_pr(pr, settings, budget=budget)
        if budget is not None
        else review_pr(pr, settings)
    )
    rec = score_pr(
        pr,
        comments,
        repo,
        number,
        settings.model,
        settings.min_confidence,
        settings.reasoning,
    )
    rec["repo_context_requested"] = pr.get("repo_context_requested", 0)
    rec["repo_context_retrieved"] = pr.get("repo_context_retrieved", 0)
    if "repo_context_outcomes" in pr:
        rec["repo_context_outcomes"] = pr["repo_context_outcomes"]
    if spend is not None and budget is not None:
        rec["benchmark_run"] = spend.run_identity
        rec["spend_attestation"] = spend.attestation(budget)
    return rec


def run(
    manifest_path: str,
    out_path: str,
    workers: int,
    limit: int | None,
    *,
    experiment_id: str | None = None,
    experiment_budget_usd=None,
    run_tag: str | None = None,
    review_budget_usd=None,
    max_completion_tokens: int | None = None,
    max_rpc_cost_usd=None,
    provider_only: str | None = None,
    budget_manifest_path: str | Path | None = None,
    spend_cap_id: str | None = None,
    expected_budget_manifest_sha256: str | None = None,
) -> int:
    if (
        experiment_id is None
        or experiment_budget_usd is None
        or run_tag is None
        or review_budget_usd is None
        or max_completion_tokens is None
        or provider_only is None
    ):
        raise ValueError(
            "budgeted spend settings are required: experiment_id, "
            "experiment_budget_usd, run_tag, review_budget_usd, "
            "max_completion_tokens, and provider_only"
        )
    output_file = Path(out_path).expanduser()
    if output_file.is_symlink():
        raise ValueError("benchmark output path must not be a symlink")
    if output_file.exists() and not output_file.is_file():
        raise ValueError("benchmark output path must be a regular file")
    out_path = str(output_file)
    if spend_cap_id is not None and spend_cap_id != experiment_id and workers != 1:
        raise ValueError("shared campaign-cap route runs require workers=1")
    if (
        spend_cap_id is not None
        and spend_cap_id != experiment_id
        and max_rpc_cost_usd is None
    ):
        raise ValueError("shared campaign-cap route runs require max_rpc_cost_usd")
    shared_campaign = spend_cap_id is not None and spend_cap_id != experiment_id
    if shared_campaign and expected_budget_manifest_sha256 is None:
        raise ValueError(
            "shared campaign-cap route runs require expected_budget_manifest_sha256"
        )
    if expected_budget_manifest_sha256 is not None and (
        not isinstance(expected_budget_manifest_sha256, str)
        or not _SHA256_RE.fullmatch(expected_budget_manifest_sha256)
    ):
        raise ValueError("expected_budget_manifest_sha256 must be 64 lowercase hex characters")
    manifest_file = Path(manifest_path)
    budget_file = Path(budget_manifest_path or manifest_path)
    if manifest_file.resolve() == budget_file.resolve():
        budget_manifest, budget_manifest_sha256 = load_manifest_snapshot(budget_file)
        manifest = budget_manifest
    else:
        manifest = load_manifest(manifest_file)
        budget_manifest, budget_manifest_sha256 = load_manifest_snapshot(budget_file)
    if (
        expected_budget_manifest_sha256 is not None
        and budget_manifest_sha256 != expected_budget_manifest_sha256
    ):
        raise ValueError("budget manifest SHA-256 mismatch")
    keys = _manifest_keys(manifest, "manifest")
    budget_refs = _manifest_refs(budget_manifest, "budget manifest")
    budget_keys = list(budget_refs)
    if not set(keys) <= set(budget_keys):
        raise ValueError("run manifest contains PRs outside the frozen budget manifest")
    for entry, key in zip(manifest, keys, strict=True):
        if "base_sha" not in entry and "head_sha" not in entry:
            continue
        if (entry.get("base_sha"), entry.get("head_sha")) != budget_refs[key]:
            raise ValueError(
                f"run manifest refs for {key[0]}#{key[1]} differ from frozen budget manifest"
            )
    if spend_cap_id is not None and spend_cap_id != experiment_id:
        preflight_entries = [
            {
                "repo": repo,
                "number": number,
                "base_sha": budget_refs[(repo, number)][0],
                "head_sha": budget_refs[(repo, number)][1],
            }
            for repo, number in keys
        ]
        verified = validate_current_refs(preflight_entries)
        print(f"source ref preflight passed: {verified}/{verified} exact base/head refs", flush=True)
    settings = pin_benchmark_provider(Settings.from_env(), provider_only)
    if output_file.is_symlink():
        raise ValueError("benchmark output path must not be a symlink")
    if output_file.exists() and not output_file.is_file():
        raise ValueError("benchmark output path must be a regular file")
    spend = BenchmarkSpend(
        experiment_id=experiment_id,
        experiment_budget_usd=experiment_budget_usd,
        spend_cap_id=spend_cap_id,
        run_tag=run_tag,
        review_budget_usd=review_budget_usd,
        max_completion_tokens=max_completion_tokens,
        max_rpc_cost_usd=max_rpc_cost_usd,
        budget_manifest_sha256=expected_budget_manifest_sha256,
        manifest_entries=budget_manifest,
        settings=settings,
    )
    with _benchmark_run_lock(
        run_tag,
        out_path,
        spend.spend_cap_id,
        experiment_id=spend.experiment_id,
    ):
        return _run_manifest_records(
            manifest, out_path, workers, limit, settings, spend
        )


def _run_manifest_records(
    manifest: list[dict],
    out_path: str,
    workers: int,
    limit: int | None,
    settings: Settings,
    spend: BenchmarkSpend,
) -> int:
    done = load_done(Path(out_path), expected_run=spend.run_identity)
    todo = [entry for entry in manifest if (entry["repo"], entry["number"]) not in done]
    if limit is not None:  # `if limit:` would treat --limit 0 as no limit
        todo = todo[:limit]
    print(f"{len(manifest)} in manifest, {len(done)} done, {len(todo)} to do",
          flush=True)
    spend_limits = f"spend ceiling: ${spend.review_budget_usd} per PR"
    if spend.max_rpc_cost_usd is not None:
        spend_limits += f"; per-RPC bound cap ${spend.max_rpc_cost_usd}"
    print(
        f"{spend_limits}; ${spend.total_ceiling_usd} shared campaign cap; provider "
        f"{_benchmark_provider_label(settings.routes[0])}",
        flush=True,
    )
    lock = threading.Lock()
    processed = 0
    budget_stop_reason = None
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    if todo:
        _ensure_jsonl_append_boundary(Path(out_path))

    def record_error(entry: dict, error: Exception) -> tuple[dict, str | None]:
        stop_reason = None
        if isinstance(error, BudgetExceeded):
            stop_reason = "shared_spend_cap_exhausted"
        elif isinstance(error, RpcBudgetExceeded):
            stop_reason = "per_rpc_cap_exceeded"
        elif isinstance(error, providers.UnpriceableRoute):
            stop_reason = "unpriceable_route"
        elif isinstance(error, SpendAttemptUnsettled):
            if error.status_code == 402:
                stop_reason = "provider_http_402"
            elif error.status_code is not None and 400 <= error.status_code < 500:
                # 429 and 404 are transient provider rejections (not sent, no charge);
                # neither must stop the cohort.
                if error.status_code not in (404, 429):
                    stop_reason = f"provider_http_{error.status_code}"
        return (
            {
                "repo": entry["repo"],
                "number": entry["number"],
                "status": "error",
                "error": f"{type(error).__name__}: {error}",
                "benchmark_run": spend.run_identity,
            },
            stop_reason,
        )

    def append_record(fh, record: dict) -> None:
        nonlocal processed
        with lock:
            fh.write(json.dumps(record) + "\n")
            fh.flush()
            processed += 1
            print(
                f"  [{processed}/{len(todo)}] {record['repo']}#{record['number']}"
                f" status={record['status']} comments={len(record.get('engine_comments', []))}",
                flush=True,
            )
            if processed % 25 == 0 or processed == len(todo):
                print(f"  {processed}/{len(todo)} done", flush=True)

    def announce_budget_stop(reason: str) -> None:
        print(
            f"BUDGET_STOP={reason}; canceled queued PRs; "
            "preserve this partial route artifact and do not merge it",
            flush=True,
        )

    if workers == 1:
        with _open_regular_file_nofollow(
            Path(out_path), os.O_WRONLY | os.O_APPEND | os.O_CREAT, "a"
        ) as output:
            for entry in todo:
                try:
                    record = process_one(entry, settings, spend=spend)
                    stop_reason = None
                except Exception as error:  # noqa: BLE001 — retain per-PR evidence
                    record, stop_reason = record_error(entry, error)
                append_record(output, record)
                if stop_reason is not None:
                    announce_budget_stop(stop_reason)
                    return 2
        return 0

    with (
        _open_regular_file_nofollow(
            Path(out_path), os.O_WRONLY | os.O_APPEND | os.O_CREAT, "a"
        ) as output,
        ThreadPoolExecutor(max_workers=workers) as pool,
    ):
        futures = {
            pool.submit(process_one, entry, settings, spend=spend): entry
            for entry in todo
        }
        for future in as_completed(futures):
            if future.cancelled():
                continue
            entry = futures[future]
            try:
                record = future.result()
                stop_reason = None
            except Exception as error:  # noqa: BLE001 — retain per-PR evidence
                record, stop_reason = record_error(entry, error)
            append_record(output, record)
            if stop_reason is not None and budget_stop_reason is None:
                budget_stop_reason = stop_reason
                for pending in futures:
                    if pending is not future:
                        pending.cancel()
                announce_budget_stop(stop_reason)
    return 2 if budget_stop_reason is not None else 0


def aggregate(results_path: str) -> int:
    recs = [json.loads(line) for line in Path(results_path).read_text().splitlines()
            if line.strip()]
    ok = [r for r in recs if r.get("status") == "ok"]
    seen_success_keys = set()
    for record in ok:
        key = (record.get("repo"), record.get("number"))
        if key in seen_success_keys:
            raise ValueError(
                f"duplicate successful PR result for {key[0]}#{key[1]}"
            )
        seen_success_keys.add(key)
        run_bound = "benchmark_run" in record
        if not is_complete_success_record(record, verify_matcher=run_bound):
            raise ValueError(
                f"{record.get('repo')}#{record.get('number')} has invalid status=ok score data"
            )
        if run_bound:
            spend_error = run_bound_spend_error(record)
            if spend_error is not None:
                raise ValueError(
                    f"{record.get('repo')}#{record.get('number')} has invalid "
                    f"persisted spend evidence: {spend_error}"
                )
    errs = [r for r in recs if r.get("status") == "error"]
    nogt = [r for r in recs if r.get("status") == "no-ground-truth"]
    if not ok:
        print(f"no scored PRs (ok={len(ok)} errors={len(errs)} "
              f"no-ground-truth={len(nogt)})")
        return 1

    total_engine = sum(r["metrics"]["engine_comments"] for r in ok)
    total_matched = sum(r["metrics"]["matched"] for r in ok)
    total_gt = sum(r["metrics"]["gt_issues"] for r in ok)
    total_matched_gt = sum(r["metrics"]["matched_gt"] for r in ok)
    total_nits = sum(r["metrics"]["nits"] for r in ok)
    med = statistics.median(r["metrics"]["engine_comments"] for r in ok)
    precision = total_matched / total_engine if total_engine else 0.0
    recall = total_matched_gt / total_gt if total_gt else 0.0
    print(f"scored PRs: {len(ok)}  (errors: {len(errs)}, no-ground-truth: {len(nogt)})")
    print(f"engine comments: {total_engine}  matcher-positive: {total_matched}  "
          f"nits: {total_nits}")
    print(f"human comments: {total_gt}  matcher-positive issues: {total_matched_gt}")
    print(f"mechanical matcher precision (upper bound): {precision:.3f}")
    print(f"mechanical matcher recall (unverified):  {recall:.3f}")
    print(f"median comments/PR: {med:.1f}   nit rate: "
          f"{total_nits / total_engine if total_engine else 0:.3f}")

    by_repo: dict[str, list[dict]] = {}
    for r in ok:
        by_repo.setdefault(r["repo"], []).append(r)
    print(f"\n{'repo':28s} {'PRs':>4s} {'ours':>5s} {'m+':>7s} "
          f"{'mech_p':>6s} {'humans':>6s} {'mech_r':>6s}")
    for repo, rs in sorted(by_repo.items()):
        e = sum(r["metrics"]["engine_comments"] for r in rs)
        m_ = sum(r["metrics"]["matched"] for r in rs)
        g = sum(r["metrics"]["gt_issues"] for r in rs)
        mg = sum(r["metrics"]["matched_gt"] for r in rs)
        print(f"{repo:28s} {len(rs):>4d} {e:>5d} {m_:>7d} "
              f"{m_ / e if e else 0:>6.3f} {g:>6d} {mg / g if g else 0:>6.3f}")

    # unmatched engine comments: either noise or true positives humans missed
    unmatched = []
    for r in ok:
        for c in unmatched_comments(r.get("engine_comments", []), r.get("matched", [])):
            unmatched.append((r["repo"], r["number"], c))
    print(f"\nunmatched engine comments (noise OR humans-missed): {len(unmatched)}")
    for repo, number, c in unmatched[:15]:
        print(f"  [{repo}#{number}] {c['severity']}/{c['category']} "
              f"conf {c['confidence']:.2f} {c['title']}")
        print(f"    {c['body'][:160]}")
    return 0


def validate_serving_identity(
    results_paths: list[str | Path],
    manifest_path: str | Path | None = None,
    *,
    corpus_identity_path: str | Path | None = None,
) -> int:
    """Require complete manifest coverage and one served identity per run set."""
    if not results_paths:
        print("ERROR: serving validation requires a result file", file=sys.stderr)
        return 1
    resolved_paths = [Path(path).expanduser().resolve() for path in results_paths]
    if len(resolved_paths) != len(set(resolved_paths)):
        print("ERROR: serving validation received the same artifact more than once", file=sys.stderr)
        return 1
    if len(results_paths) == 1 and manifest_path is None:
        print(
            "ERROR: single-run serving validation requires an exact manifest",
            file=sys.stderr,
        )
        return 1
    expected_refs = None
    expected_keys = None
    validation_manifest_sha256 = None
    if manifest_path is not None:
        try:
            validation_manifest, validation_manifest_sha256 = load_manifest_snapshot(
                Path(manifest_path)
            )
            expected_refs = _manifest_refs(
                validation_manifest, "validation manifest"
            )
            expected_keys = set(expected_refs)
            if corpus_identity_path is not None:
                validate_corpus_identity(expected_keys, corpus_identity_path)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"ERROR: invalid validation manifest: {exc}", file=sys.stderr)
            return 1
    current_ledger_id = benchmark_spend_ledger_id()
    if current_ledger_id is None:
        print(
            "ERROR: canonical benchmark spend ledger is missing or has no valid instance identity",
            file=sys.stderr,
        )
        return 1
    try:
        spend_store = DeliveryStore(
            DEFAULT_BENCHMARK_SPEND_DB.expanduser().resolve(), read_only=True
        )
    except (OSError, sqlite3.Error, ValueError) as exc:
        print(f"ERROR: cannot read canonical benchmark spend ledger: {exc}", file=sys.stderr)
        return 1
    expected: tuple[str, str, str] | None = None
    expected_experiment: tuple[str, str, str] | None = None
    active_caps: dict[str, str] = {}
    experiment_cap_mappings: dict[str, str | None] = {}
    cap_manifest_digests: dict[str, str | None] = {}
    persisted_run_scopes: dict[str, dict | None] = {}
    first_arm_keys: set[tuple[str, int]] | None = None
    arm_run_identities = []
    records_checked = 0
    errors = []
    for results_path in resolved_paths:
        arm_keys: set[tuple[str, int]] = set()
        arm_run_identity = None
        lines = Path(results_path).read_text().splitlines()
        for line_number, line in enumerate(lines, 1):
            if not line.strip():
                continue
            record = json.loads(line)
            key = f"{record.get('repo')}#{record.get('number')}"
            repo, number = record.get("repo"), record.get("number")
            if (
                not isinstance(repo, str)
                or not repo.strip()
                or isinstance(number, bool)
                or not isinstance(number, int)
                or number <= 0
            ):
                errors.append(f"{results_path}:{line_number} has invalid PR identity")
                continue
            pr_key = (repo, number)
            if pr_key in arm_keys:
                errors.append(f"{results_path}:{line_number} duplicates {key}")
            arm_keys.add(pr_key)
            run_identity = record.get("benchmark_run")
            persisted_scope_payload = None
            if not _is_benchmark_run_identity(run_identity):
                errors.append(
                    f"{results_path}:{line_number} {key} lacks valid benchmark artifact identity"
                )
            else:
                run_tag = run_identity["run_tag"]
                if run_tag not in persisted_run_scopes:
                    try:
                        persisted_run_scopes[run_tag] = _persisted_benchmark_run_scope(
                            run_tag
                        )
                    except (OSError, sqlite3.Error, ValueError) as exc:
                        errors.append(
                            f"{results_path}:{line_number} {key} cannot read its "
                            f"persisted benchmark run scope: {exc}"
                        )
                        persisted_run_scopes[run_tag] = None
                persisted_scope = persisted_run_scopes[run_tag]
                if (
                    persisted_scope is None
                    or persisted_scope["scope_sha256"] != run_identity["scope_sha256"]
                ):
                    errors.append(
                        f"{results_path}:{line_number} {key} benchmark run scope "
                        "does not match its persisted identity"
                    )
                else:
                    scope_payload = persisted_scope["scope"]
                    persisted_scope_payload = scope_payload
                    if (
                        scope_payload.get("run_tag") != run_tag
                        or scope_payload.get("repo_context")
                        is not run_identity["repo_context"]
                        or scope_payload.get("spend_ledger_id")
                        != run_identity["ledger_id"]
                        or scope_payload.get("spend_cap_id")
                        != run_identity.get("spend_cap_id")
                        or scope_payload.get("budget_manifest_sha256")
                        != run_identity.get("budget_manifest_sha256")
                    ):
                        errors.append(
                            f"{results_path}:{line_number} {key} run metadata "
                            "does not match its persisted scope"
                        )
                    if expected_refs is not None:
                        expected_scope_manifest = [
                            {
                                "repo": repo,
                                "number": number,
                                "base_sha": refs[0],
                                "head_sha": refs[1],
                            }
                            for (repo, number), refs in sorted(expected_refs.items())
                        ]
                        if scope_payload.get("manifest") != expected_scope_manifest:
                            errors.append(
                                f"{results_path}:{line_number} {key} persisted run "
                                "manifest differs from validation manifest"
                            )
                if arm_run_identity is None:
                    arm_run_identity = run_identity
                elif run_identity != arm_run_identity:
                    errors.append(
                        f"{results_path}:{line_number} {key} belongs to a different benchmark run scope"
                    )
            if expected_refs is not None and (
                record.get("repo_base_sha"), record.get("repo_head_sha")
            ) != expected_refs.get(pr_key):
                errors.append(
                    f"{results_path}:{line_number} {key} source refs differ "
                    "from validation manifest"
                )
            if record.get("status") != "ok":
                errors.append(f"{results_path}:{line_number} {key} is not status=ok")
                continue
            if not is_complete_success_record(record, verify_matcher=True):
                errors.append(
                    f"{results_path}:{line_number} {key} has incomplete or "
                    "matcher-inconsistent score data"
                )
                continue
            attestation = record.get("spend_attestation")
            if (
                not isinstance(attestation, dict)
                or attestation.get("attestation_valid") is not True
            ):
                errors.append(
                    f"{results_path}:{line_number} {key} lacks valid serving attestation"
                )
                continue
            run_manifest_sha256 = (
                run_identity.get("budget_manifest_sha256")
                if isinstance(run_identity, dict)
                else None
            )
            if run_manifest_sha256 != attestation.get("budget_manifest_sha256"):
                errors.append(
                    f"{results_path}:{line_number} {key} has mismatched manifest digest attestation"
                )
                continue
            if (
                run_manifest_sha256 is not None
                and validation_manifest_sha256 is not None
                and run_manifest_sha256 != validation_manifest_sha256
            ):
                errors.append(
                    f"{results_path}:{line_number} {key} manifest digest differs "
                    "from validation manifest bytes"
                )
                continue
            experiment_id = attestation.get("experiment_id")
            if (
                persisted_scope_payload is None
                or persisted_scope_payload.get("experiment_id") != experiment_id
            ):
                errors.append(
                    f"{results_path}:{line_number} {key} experiment identity "
                    "does not match its persisted run scope"
                )
                continue
            experiment_spend = attestation.get("experiment_spend")
            if (
                not isinstance(experiment_id, str)
                or not experiment_id.strip()
                or not isinstance(experiment_spend, dict)
                or not isinstance(experiment_spend.get("limit_usd"), str)
            ):
                errors.append(
                    f"{results_path}:{line_number} {key} lacks shared experiment-cap attestation"
                )
                continue
            declared_cap_id = attestation.get("spend_cap_id", experiment_id)
            if declared_cap_id != experiment_id and run_manifest_sha256 is None:
                errors.append(
                    f"{results_path}:{line_number} {key} shared campaign artifact "
                    "lacks its budget manifest digest"
                )
                continue
            ledger_id = attestation.get("spend_ledger_id")
            if (
                not isinstance(ledger_id, str)
                or not _SHA_RE.fullmatch(ledger_id)
                or ledger_id != current_ledger_id
                or not _is_benchmark_run_identity(run_identity)
                or run_identity["ledger_id"] != ledger_id
            ):
                errors.append(
                    f"{results_path}:{line_number} {key} has mismatched spend-ledger identity"
                )
                continue
            identity_cap_id = run_identity.get("spend_cap_id", experiment_id)
            if (
                not isinstance(declared_cap_id, str)
                or not _RUN_TAG_RE.fullmatch(declared_cap_id)
                or declared_cap_id != identity_cap_id
            ):
                errors.append(
                    f"{results_path}:{line_number} {key} has mismatched spend-cap identity"
                )
                continue
            if experiment_id not in experiment_cap_mappings:
                try:
                    experiment_cap_mappings[experiment_id] = (
                        _persisted_experiment_spend_cap_id(experiment_id)
                    )
                except (OSError, sqlite3.Error, ValueError) as exc:
                    errors.append(
                        f"{results_path}:{line_number} {key} cannot read its "
                        f"persisted experiment-to-cap mapping: {exc}"
                    )
                    continue
            persisted_cap_id = experiment_cap_mappings[experiment_id]
            if (
                (persisted_cap_id is None and declared_cap_id != experiment_id)
                or (
                    persisted_cap_id is not None
                    and persisted_cap_id != declared_cap_id
                )
            ):
                errors.append(
                    f"{results_path}:{line_number} {key} experiment {experiment_id!r} "
                    f"is not mapped to declared spend cap {declared_cap_id!r}"
                )
                continue
            if declared_cap_id not in cap_manifest_digests:
                try:
                    cap_manifest_digests[declared_cap_id] = (
                        _persisted_spend_cap_manifest_sha256(declared_cap_id)
                    )
                except (OSError, sqlite3.Error, ValueError) as exc:
                    errors.append(
                        f"{results_path}:{line_number} {key} cannot read its "
                        f"persisted cap manifest binding: {exc}"
                    )
                    continue
            if cap_manifest_digests[declared_cap_id] != run_manifest_sha256:
                errors.append(
                    f"{results_path}:{line_number} {key} manifest digest is not "
                    f"bound to spend cap {declared_cap_id!r}"
                )
                continue
            if declared_cap_id not in active_caps:
                try:
                    cap_state = spend_store.spend_cap_state(declared_cap_id)
                    cap_limit = cap_state.get("limit_usd")
                    if not isinstance(cap_limit, str):
                        raise ValueError("persisted cap has no string limit")
                    active_caps[declared_cap_id] = cap_limit
                except (KeyError, OSError, sqlite3.Error, ValueError) as exc:
                    errors.append(
                        f"{results_path}:{line_number} {key} is not backed by a "
                        f"persisted spend cap: {exc}"
                    )
                    continue
            if active_caps[declared_cap_id] != experiment_spend["limit_usd"]:
                errors.append(
                    f"{results_path}:{line_number} {key} cap limit "
                    f"{experiment_spend['limit_usd']!r} differs from persisted "
                    f"limit {active_caps[declared_cap_id]!r}"
                )
                continue
            cap_identity = (declared_cap_id, experiment_spend["limit_usd"], ledger_id)
            if expected_experiment is None:
                expected_experiment = cap_identity
            elif cap_identity != expected_experiment:
                errors.append(
                    f"{results_path}:{line_number} {key} used spend cap "
                    f"{cap_identity!r}, expected {expected_experiment!r}"
                )
                continue
            attempt_error = _persisted_spend_attempt_error(
                spend_store,
                record,
                run_identity,
                attestation,
                declared_cap_id,
            )
            if attempt_error is not None:
                errors.append(
                    f"{results_path}:{line_number} {key} {attempt_error}"
                )
                continue
            model = attestation.get("served_model")
            provider = attestation.get("provider")
            quantization = attestation.get("quantization")
            if (
                not isinstance(model, str)
                or not model.strip()
                or not isinstance(provider, str)
                or not provider.strip()
                or not isinstance(quantization, str)
                or not quantization.strip()
            ):
                errors.append(
                    f"{results_path}:{line_number} {key} lacks served model/provider/quantization"
                )
                continue
            identity = (model, provider, quantization)
            if expected is None:
                expected = identity
            elif identity != expected:
                errors.append(
                    f"{results_path}:{line_number} {key} served {identity!r}, "
                    f"expected {expected!r}"
                )
            records_checked += 1
        if not arm_keys:
            errors.append(f"{results_path} contains no PR records")
        arm_run_identities.append(arm_run_identity)
        if first_arm_keys is None:
            first_arm_keys = arm_keys
        elif arm_keys != first_arm_keys:
            missing = sorted(first_arm_keys - arm_keys)
            extra = sorted(arm_keys - first_arm_keys)
            errors.append(
                f"{results_path} PR keys differ from first arm; "
                f"missing={missing[:5]!r}, extra={extra[:5]!r}"
            )
        if expected_keys is not None and arm_keys != expected_keys:
            missing = sorted(expected_keys - arm_keys)
            extra = sorted(arm_keys - expected_keys)
            errors.append(
                f"{results_path} PR keys differ from validation manifest; "
                f"missing={missing[:5]!r}, extra={extra[:5]!r}"
            )
    if benchmark_spend_ledger_id() != current_ledger_id:
        errors.append("canonical benchmark spend ledger changed during validation")
    if len(arm_run_identities) > 1 and all(arm_run_identities):
        run_tags = [identity["run_tag"] for identity in arm_run_identities]
        scope_hashes = [identity["scope_sha256"] for identity in arm_run_identities]
        if len(run_tags) != len(set(run_tags)) or len(scope_hashes) != len(set(scope_hashes)):
            errors.append("serving comparison reuses a benchmark run artifact across arms")
        if len(arm_run_identities) == 2 and [
            identity["repo_context"] for identity in arm_run_identities
        ] != [False, True]:
            errors.append("two-arm serving comparison requires prompt then context artifacts")
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    if expected is None:
        print("ERROR: no attested records to compare", file=sys.stderr)
        return 1
    print(
        f"serving identity consistent: {records_checked} records; "
        f"{len(first_arm_keys or set())} PR keys per arm; "
        f"model={expected[0]} provider={expected[1]} quantization={expected[2]}"
    )
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest", help="JSONL of candidate PRs (repo, number)")
    ap.add_argument("--budget-manifest", help="full frozen set; retry manifests must be subsets")
    ap.add_argument(
        "--expected-budget-manifest-sha256",
        help="expected SHA-256 of exact budget-manifest file bytes",
    )
    ap.add_argument("--out", default="data/results.jsonl")
    ap.add_argument("--pin-manifest", action="store_true",
                    help="fetch and freeze exact base/head SHAs; no model calls")
    ap.add_argument("--error-manifest-from",
                    help="write a fresh error-only retry manifest from this results file")
    ap.add_argument("--merge-results", nargs="+",
                    help="merge raw/retry files into one exact successful artifact")
    ap.add_argument("--aggregate", help="aggregate an existing results JSONL")
    ap.add_argument(
        "--validate-serving",
        nargs="+",
        metavar="RESULTS",
        help="compare actual model/provider/quantization attestations across arms",
    )
    ap.add_argument(
        "--validate-manifest",
        help="fixed manifest whose exact PR keys every arm must cover",
    )
    ap.add_argument(
        "--corpus-identity",
        help="expected complete-corpus keyset identity for pin/serving validation",
    )
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--experiment-id", help="unique route-specific experiment identity")
    ap.add_argument(
        "--spend-cap-id",
        help="optional shared campaign cap ID across route-specific experiments",
    )
    ap.add_argument(
        "--experiment-budget-usd",
        help="durable total ceiling shared across all arms and retries",
    )
    ap.add_argument("--run-tag", help="stable, arm-specific tag reused for exact retries")
    ap.add_argument("--max-review-cost-usd", help="durable per-PR spend ceiling")
    ap.add_argument(
        "--max-rpc-cost-usd", help="hard upper bound for each physical provider RPC"
    )
    ap.add_argument("--max-completion-tokens", type=int)
    ap.add_argument("--provider-only", help="one exact pinned serving provider")
    ap.add_argument(
        "--close-experiment",
        help="close one route-specific experiment; shared campaign caps stay open",
    )
    ap.add_argument(
        "--close-spend-cap",
        help="close a shared campaign cap after all route experiments finish",
    )
    args = ap.parse_args(argv)
    if args.close_spend_cap:
        if args.close_experiment or any(
            (
                args.manifest,
                args.budget_manifest,
                args.expected_budget_manifest_sha256,
                args.pin_manifest,
                args.error_manifest_from,
                args.merge_results,
                args.aggregate,
                args.validate_serving,
                args.validate_manifest,
                args.experiment_id,
                args.spend_cap_id,
                args.experiment_budget_usd,
                args.run_tag,
                args.max_review_cost_usd,
                args.max_rpc_cost_usd,
                args.max_completion_tokens,
                args.provider_only,
                args.corpus_identity,
            )
        ):
            ap.error("--close-spend-cap is exclusive with benchmark run modes")
        closed = close_benchmark_spend_cap(args.close_spend_cap)
        status = "closed" if closed else "already closed"
        print(f"benchmark spend cap {args.close_spend_cap!r} {status}; reservations preserved")
        return 0
    if args.close_experiment:
        if any(
            (
                args.manifest,
                args.budget_manifest,
                args.expected_budget_manifest_sha256,
                args.pin_manifest,
                args.error_manifest_from,
                args.merge_results,
                args.aggregate,
                args.validate_serving,
                args.validate_manifest,
                args.experiment_id,
                args.spend_cap_id,
                args.experiment_budget_usd,
                args.run_tag,
                args.max_review_cost_usd,
                args.max_rpc_cost_usd,
                args.max_completion_tokens,
                args.provider_only,
                args.corpus_identity,
            )
        ):
            ap.error("--close-experiment is exclusive with benchmark run modes")
        closed = close_benchmark_experiment(args.close_experiment)
        status = "closed" if closed else "already closed"
        print(f"benchmark experiment {args.close_experiment!r} {status}; reservations preserved")
        return 0
    if args.pin_manifest:
        if (
            not args.manifest
            or args.spend_cap_id
            or args.expected_budget_manifest_sha256
            or args.aggregate
            or args.validate_serving
            or args.error_manifest_from
            or args.merge_results
            or args.max_rpc_cost_usd
        ):
            ap.error("--pin-manifest requires --manifest and is exclusive with other modes")
        count = pin_manifest(
            args.manifest,
            args.out,
            workers=args.workers,
            corpus_identity_path=args.corpus_identity,
        )
        print(f"pinned base/head SHAs for {count} PRs to {args.out}")
        return 0
    if args.error_manifest_from:
        if (
            args.aggregate
            or args.validate_serving
            or args.merge_results
            or args.spend_cap_id
            or args.expected_budget_manifest_sha256
            or args.max_rpc_cost_usd
        ):
            ap.error("--error-manifest-from is exclusive with other modes")
        count = write_error_manifest(args.error_manifest_from, args.out)
        print(f"wrote {count} retry PR keys to {args.out}")
        return 0
    if args.merge_results:
        if (
            not args.manifest
            or args.aggregate
            or args.validate_serving
            or args.spend_cap_id
            or args.expected_budget_manifest_sha256
            or args.max_rpc_cost_usd
        ):
            ap.error("--merge-results requires --manifest and is exclusive with other modes")
        count = merge_results(args.manifest, args.merge_results, args.out)
        print(f"merged {count} exact manifest PRs to {args.out}")
        return 0
    if args.validate_serving:
        if (
            args.aggregate
            or args.spend_cap_id
            or args.max_rpc_cost_usd
            or args.expected_budget_manifest_sha256
        ):
            ap.error("--validate-serving is exclusive with aggregate and spend-cap run settings")
        if not args.validate_manifest:
            ap.error("--validate-serving requires --validate-manifest")
        return validate_serving_identity(
            args.validate_serving,
            args.validate_manifest,
            corpus_identity_path=args.corpus_identity,
        )
    if args.aggregate:
        if (
            args.corpus_identity
            or args.spend_cap_id
            or args.max_rpc_cost_usd
            or args.expected_budget_manifest_sha256
        ):
            ap.error("--corpus-identity and --spend-cap-id require a compatible run mode")
        return aggregate(args.aggregate)
    if args.corpus_identity:
        ap.error("--corpus-identity requires --pin-manifest or --validate-serving")
    if not args.manifest:
        ap.error("--manifest required unless --aggregate")
    required = (
        args.experiment_id,
        args.experiment_budget_usd,
        args.run_tag,
        args.max_review_cost_usd,
        args.max_completion_tokens,
        args.provider_only,
    )
    if any(value is None for value in required):
        ap.error(
            "budgeted benchmark requires --experiment-id, "
            "--experiment-budget-usd, --run-tag, "
            "--max-review-cost-usd, --max-completion-tokens, and --provider-only"
        )
    if (
        args.spend_cap_id
        and args.spend_cap_id != args.experiment_id
        and args.max_rpc_cost_usd is None
    ):
        ap.error("shared campaign-cap route runs require --max-rpc-cost-usd")
    if (
        args.spend_cap_id
        and args.spend_cap_id != args.experiment_id
        and args.expected_budget_manifest_sha256 is None
    ):
        ap.error(
            "shared campaign-cap route runs require "
            "--expected-budget-manifest-sha256"
        )
    return run(
        args.manifest,
        args.out,
        args.workers,
        args.limit,
        experiment_id=args.experiment_id,
        spend_cap_id=args.spend_cap_id,
        experiment_budget_usd=args.experiment_budget_usd,
        run_tag=args.run_tag,
        review_budget_usd=args.max_review_cost_usd,
        max_completion_tokens=args.max_completion_tokens,
        max_rpc_cost_usd=args.max_rpc_cost_usd,
        provider_only=args.provider_only,
        budget_manifest_path=args.budget_manifest,
        expected_budget_manifest_sha256=args.expected_budget_manifest_sha256,
    )


if __name__ == "__main__":
    sys.exit(main())
