"""The plan's Week-1 bash block is a protocol, not pseudocode.

Two failure modes are guarded here, both found by review after the
block had "passed" a weaker test:

- A `\\ # comment` on the REVIEW_MODEL line once left the variable
  unset (`: command not found` — the double backslash escaped itself
  instead of continuing the line), so the documented command silently
  benchmarked the config default (:floor, 0.375 precision) instead of
  the standard tier it specifies.
- The block once instructed two `eval.store ingest` commands under one
  `--version` tag. `ingest` is delete-then-insert per version, so the
  second ingest wiped the first set's rows: the gates saw
  `weak: 0 posted` and the verdicts ingest died on phantom references.

The test therefore executes the block end to end against a real temp
DB: only the benchmark invocation (the LLM/network part) is stubbed,
with a results fabricator; `ingest`, the referential check, and
`gates` all run for real. A stub that merely records argv structurally
cannot catch store-level ordering bugs.
"""
import json
import hashlib
import os
import re
import shlex
import sqlite3
import subprocess
from decimal import Decimal
from pathlib import Path

import pytest

from eval import store as score_store
from eval import benchmark as benchmark_runner
from eval.comment_match import record_fingerprint
from eval.manifest_identity import keyset_identity
from delivery.store import DeliveryStore
from engine.config import Route, Settings

REPO = Path(__file__).resolve().parent.parent
PLAN = REPO / ".hermes" / "plans" / "gaps-and-plan.md"

STUB = '''#!/usr/bin/env python3
"""Stand-in for the review engine: fabricate results-shaped records
from the manifest, delegate everything else to the real interpreter."""
import json, os, subprocess, sys
from pathlib import Path

VENV_PY = "@@VENV_PY@@"
REPO_ROOT = "@@REPO_ROOT@@"
argv = sys.argv[1:]
def opt(name):
    return argv[argv.index(name) + 1] if name in argv else None

if argv and argv[0] == "scripts/adjudicate_worklist.py":
    subprocess.run(
        [VENV_PY, str(Path(REPO_ROOT) / argv[0]), *argv[1:]], check=True
    )
    if len(argv) > 1 and argv[1] == "worklist":
        out_dir = Path(opt("--out-dir"))
        human_rows = [
            json.loads(line) for line in Path("verdicts.jsonl").read_text().splitlines()
            if line.strip()
        ]
        human = {
            (row["repo"], row["number"], row["title"]): row for row in human_rows
        }
        for shard_path in sorted(
            path for path in out_dir.glob("shard-*.jsonl")
            if "-verdicts" not in path.stem
        ):
            verdicts = []
            for line in shard_path.read_text().splitlines():
                if not line.strip():
                    continue
                pr = json.loads(line)
                for comment in pr["comments"]:
                    verdict = dict(
                        human[(pr["repo"], pr["number"], comment["title"])]
                    )
                    verdict["record_fingerprint"] = pr["record_fingerprint"]
                    verdict["comment_index"] = comment["comment_index"]
                    verdicts.append(verdict)
            verdict_path = out_dir / f"{shard_path.stem}-verdicts.jsonl"
            verdict_path.write_text("".join(json.dumps(v) + "\\n" for v in verdicts))
    sys.exit(0)

if "-m" not in argv:
    sys.exit(f"stub: unexpected invocation {argv!r}")
mod = argv[argv.index("-m") + 1]

if mod == "eval.benchmark":
    manifest, out = opt("--manifest"), opt("--out")
    recs = []
    for line in Path(manifest).read_text().splitlines():
        if not line.strip():
            continue
        e = json.loads(line)
        engine_comments = [
            {"path": "a.py", "line": i + 1, "severity": "major",
             "category": "correctness", "title": f"c{i}",
             "body": "b", "confidence": 0.8} for i in range(10)
        ]
        recs.append({
            "repo": e["repo"], "number": e["number"], "status": "ok",
            "title": "stub", "model": "stub", "min_confidence": 0.5,
            "reasoning": "medium",
            "engine_comments": engine_comments,
            "matched": [{"comment": engine_comments[i], "issue_id": f"g{i}"}
                        for i in range(9)],
            "gt_issues": [
                {"id": f"g{i}", "kind": "line", "severity": "inline",
                 "title": "h", "description": "d", "files": ["a.py"],
                 "matched": i < 9} for i in range(10)],
            "metrics": {"engine_comments": 10, "matched": 9, "nits": 0,
                        "gt_issues": 10, "matched_gt": 9,
                        "precision": 0.9, "recall": 0.9}})
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text("".join(json.dumps(r) + "\\n" for r in recs))
    env = {k: v for k, v in os.environ.items() if k.startswith("REVIEW_")}
    Path("stub-env.json").write_text(json.dumps(env, sort_keys=True))
    print(f"stub benchmark: {len(recs)} records -> {out}")
    sys.exit(0)

if mod.startswith("eval.store"):
    os.execv(VENV_PY, [VENV_PY, *argv])

sys.exit(f"stub: unexpected module {mod!r}")
'''


W35_STUB = '''#!/usr/bin/env python3
"""Offline executor: fabricate only PR fetch/model responses."""
import hashlib, json, os, sqlite3, subprocess, sys
from pathlib import Path

VENV_PY = "@@VENV_PY@@"
REPO_ROOT = "@@REPO_ROOT@@"
argv = sys.argv[1:]
def opt(name):
    return argv[argv.index(name) + 1] if name in argv else None

def configure_test_ledger():
    sys.path.insert(0, REPO_ROOT)
    from eval import benchmark
    benchmark.DEFAULT_BENCHMARK_SPEND_DB = Path.cwd() / ".benchmark-spend.sqlite3"
    return benchmark

if argv and argv[0] == "scripts/adjudicate_worklist.py":
    subprocess.run([VENV_PY, str(Path(REPO_ROOT) / argv[0]), *argv[1:]], check=True)
    command = argv[1]
    out_dir = Path(opt("--out-dir"))
    if command == "matched-worklist":
        rows = [json.loads(line) for line in (out_dir / "worklist.jsonl").read_text().splitlines()
                if line.strip()]
        verdicts = []
        for row in rows:
            for pair in row["pairs"]:
                verdicts.append({
                    "repo": row["repo"], "number": row["number"],
                    "record_fingerprint": row["record_fingerprint"],
                    "comment_index": pair["comment_index"],
                    "issue_id": pair["issue_id"],
                    "repo_base_sha": row["repo_base_sha"],
                    "repo_head_sha": row["repo_head_sha"],
                    "verdict": "same", "evidence": "offline protocol fixture",
                })
        (out_dir / "match-verdicts.jsonl").write_text(
            "".join(json.dumps(row) + "\\n" for row in verdicts)
        )
    elif command == "worklist":
        for shard in sorted(path for path in out_dir.glob("shard-*.jsonl")
                            if "-verdicts" not in path.stem):
            verdicts = []
            for line in shard.read_text().splitlines():
                if not line.strip():
                    continue
                pr = json.loads(line)
                for comment in pr["comments"]:
                    verdicts.append({
                        "repo": pr["repo"], "number": pr["number"],
                        "record_fingerprint": pr["record_fingerprint"],
                        "comment_index": comment["comment_index"],
                        "repo_base_sha": pr["repo_base_sha"],
                        "repo_head_sha": pr["repo_head_sha"],
                        "title": comment["title"], "verdict": "tp",
                        "evidence": "offline protocol fixture",
                    })
            (out_dir / f"{shard.stem}-verdicts.jsonl").write_text(
                "".join(json.dumps(row) + "\\n" for row in verdicts)
            )
    sys.exit(0)

if "-m" not in argv:
    sys.exit(f"stub: unexpected invocation {argv!r}")
module = argv[argv.index("-m") + 1]
if module == "eval.benchmark":
    if "--pin-manifest" in argv:
        benchmark = configure_test_ledger()
        benchmark.fetch_pr = lambda repo, number: {
            "base_sha": "b" * 40, "head_sha": "c" * 40
        }
        sys.exit(benchmark.main(argv[2:]))
    if "--validate-serving" in argv:
        benchmark = configure_test_ledger()
        sys.exit(benchmark.main(argv[2:]))
    if "--close-experiment" in argv:
        benchmark = configure_test_ledger()
        sys.exit(benchmark.main(argv[2:]))
    if any(flag in argv for flag in ("--error-manifest-from", "--merge-results")):
        benchmark = configure_test_ledger()
        sys.exit(benchmark.main(argv[2:]))
    manifest, out = Path(opt("--manifest")), Path(opt("--out"))
    model = os.environ["REVIEW_MODEL"]
    provider = opt("--provider-only")
    expected_provider = os.environ["W35_PROVIDER_NAME"]
    if provider != expected_provider:
        sys.exit(f"provider pin {provider!r} differs from expected {expected_provider!r}")
    if os.environ.get("REVIEW_BASE_URL", ""):
        sys.exit("benchmark route must use the configured direct endpoint")
    cap = opt("--experiment-budget-usd")
    experiment_id = opt("--experiment-id")
    run_tag = opt("--run-tag")
    benchmark = configure_test_ledger()
    budget_manifest_path = opt("--budget-manifest") or str(manifest)
    budget_entries = [
        json.loads(line)
        for line in Path(budget_manifest_path).read_text().splitlines()
        if line.strip()
    ]
    from engine.config import Route, Settings
    from decimal import Decimal
    base_url = (
        "https://api.openai.com/v1"
        if expected_provider == "openai"
        else "https://integrate.api.nvidia.com/v1"
    )
    settings = Settings(
        base_url=base_url,
        api_key="offline-stub",
        model=model,
        min_confidence=0.5,
        allow_nits=False,
        reasoning=os.environ.get("REVIEW_REASONING", "medium"),
        repo_context=os.environ.get("REVIEW_REPO_CONTEXT") == "true",
        routes=(Route(expected_provider, base_url, (model,), "offline-stub"),),
    )
    settings = benchmark.pin_benchmark_provider(settings, provider)
    spend = benchmark.BenchmarkSpend(
        experiment_id=experiment_id,
        spend_cap_id=opt("--spend-cap-id"),
        experiment_budget_usd=cap,
        run_tag=run_tag,
        review_budget_usd=opt("--max-review-cost-usd") or "0.10",
        max_completion_tokens=int(opt("--max-completion-tokens") or 1024),
        max_rpc_cost_usd=opt("--max-rpc-cost-usd"),
        budget_manifest_sha256=opt("--expected-budget-manifest-sha256"),
        manifest_entries=budget_entries,
        settings=settings,
    )
    run_identity = spend.run_identity
    matched_count = 10 if os.environ.get("STUB_ALL_MATCHED") == "true" else 9
    records = []
    for entry in (json.loads(line) for line in manifest.read_text().splitlines() if line.strip()):
        budget = spend.for_pr(entry["repo"], entry["number"], entry)
        attempt_id = f"offline-{run_tag}-{entry['number']}"
        fingerprint = hashlib.sha256(attempt_id.encode()).hexdigest()
        budget.reserve(
            attempt_id, Decimal("0.0001"), request_fingerprint=fingerprint
        )
        budget.settle(
            attempt_id,
            Decimal("0.00005"),
            details={
                "request_fingerprint": fingerprint,
                "generation_id": f"offline-generation-{entry['number']}",
                "requested_model": model,
                "requested_provider": provider,
                "model": model,
                "provider": provider,
                "quantization": "fp16",
                "price_policy_id": spend.price_policy_id,
                "cost_basis": "conservative_uncached_usage_upper_bound",
                "prompt_tokens": 10,
                "completion_tokens": 10,
                "actual_cost_usd": "0.00005",
                "attestation_valid": True,
            },
        )
        attestation = spend.attestation(budget)
        comments = [
            {"path": "a.py", "line": i + 1, "severity": "major",
             "category": "correctness", "title": f"c{i}", "body": "finding",
             "confidence": 0.9}
            for i in range(10)
        ]
        matched = [
            {"comment": comments[i], "issue_id": f"g{i}"}
            for i in range(matched_count)
        ]
        records.append({
            "repo": entry["repo"], "number": entry["number"], "status": "ok",
            "model": model, "min_confidence": 0.5, "reasoning": "medium",
            "repo_base_sha": entry["base_sha"], "repo_head_sha": entry["head_sha"],
            "benchmark_run": run_identity,
            "engine_comments": comments, "matched": matched,
            "gt_issues": [
                {"id": f"g{i}", "kind": "line", "line": i + 1,
                 "severity": "major", "title": f"g{i}", "description": "ground truth",
                 "files": ["a.py"] if i < matched_count else ["other.py"],
                 "matched": i < matched_count}
                for i in range(10)
            ],
            "metrics": {"engine_comments": 10, "matched": matched_count,
                        "nits": 0, "gt_issues": 10,
                        "matched_gt": matched_count,
                        "precision": matched_count / 10,
                        "recall": matched_count / 10},
            "spend_attestation": attestation,
        })
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(json.dumps(record) + "\\n" for record in records))
    print(f"offline benchmark fixture: {len(records)} records -> {out}")
    sys.exit(0)
if module.startswith("eval.store"):
    configure_test_ledger()
    from eval import store
    if os.environ.get("STUB_FAIL_VERSIONS") == "1" and argv[2:] == ["versions"]:
        sys.exit(37)
    sys.exit(store.main(argv[2:]))
sys.exit(f"stub: unexpected module {module!r}")
'''


def _seed_passing_week35_results(root, failing_arm=None):
    data = root / "data"
    iterations = data / "iterations"
    iterations.mkdir(parents=True, exist_ok=True)
    weak = [
        json.loads(line)
        for line in (REPO / "eval/sets/weak.jsonl").read_text().splitlines()
        if line.strip()
    ]
    strong = [
        json.loads(line)
        for line in (REPO / "eval/sets/strong.jsonl").read_text().splitlines()
        if line.strip()
    ]
    entries = weak + strong
    refs = {"base_sha": "b" * 40, "head_sha": "c" * 40}
    manifest = iterations / "week35-pinned-manifest.jsonl"
    manifest.write_text("".join(
        json.dumps({"repo": entry["repo"], "number": entry["number"], **refs}) + "\n"
        for entry in entries
    ))
    db = data / "scores.db"
    ledger_path = root / ".benchmark-spend.sqlite3"
    previous_ledger_path = benchmark_runner.DEFAULT_BENCHMARK_SPEND_DB
    benchmark_runner.DEFAULT_BENCHMARK_SPEND_DB = ledger_path
    try:
        benchmark_runner._ensure_benchmark_spend_ledger()
    finally:
        benchmark_runner.DEFAULT_BENCHMARK_SPEND_DB = previous_ledger_path

    for arm in ("prompt", "context"):
        run_tag = f"week35-openai-{arm}-v2"
        repo_context = arm == "context"
        arm_passes = arm != failing_arm
        base_url = "https://api.openai.com/v1"
        settings = Settings(
            base_url=base_url,
            api_key="offline-stub",
            model="gpt-6-luna",
            min_confidence=0.5,
            allow_nits=False,
            reasoning="medium",
            repo_context=repo_context,
            routes=(Route("openai", base_url, ("gpt-6-luna",), "offline-stub"),),
        )
        settings = benchmark_runner.pin_benchmark_provider(settings, "openai")
        previous_ledger_path = benchmark_runner.DEFAULT_BENCHMARK_SPEND_DB
        benchmark_runner.DEFAULT_BENCHMARK_SPEND_DB = ledger_path
        try:
            spend = benchmark_runner.BenchmarkSpend(
                experiment_id="week35-openai-v2",
                experiment_budget_usd="39.13",
                run_tag=run_tag,
                review_budget_usd="0.10",
                max_completion_tokens=1024,
                manifest_entries=[{**entry, **refs} for entry in entries],
                settings=settings,
            )
        finally:
            benchmark_runner.DEFAULT_BENCHMARK_SPEND_DB = previous_ledger_path
        run_identity = spend.run_identity
        records = []
        for entry in entries:
            count = 2 if entry in weak else 1
            matched_count = count if arm_passes else 0
            pr = {**entry, **refs}
            budget = spend.for_pr(entry["repo"], entry["number"], pr)
            attempt_id = f"offline-{run_tag}-{entry['number']}"
            fingerprint = hashlib.sha256(attempt_id.encode()).hexdigest()
            budget.reserve(
                attempt_id,
                Decimal("0.0001"),
                request_fingerprint=fingerprint,
            )
            budget.settle(
                attempt_id,
                Decimal("0.00005"),
                details={
                    "request_fingerprint": fingerprint,
                    "generation_id": f"offline-generation-{entry['number']}",
                    "requested_model": "gpt-6-luna",
                    "requested_provider": "openai",
                    "model": "gpt-6-luna",
                    "provider": "openai",
                    "quantization": "fp16",
                    "price_policy_id": spend.price_policy_id,
                    "cost_basis": "conservative_uncached_usage_upper_bound",
                    "prompt_tokens": 10,
                    "completion_tokens": 10,
                    "actual_cost_usd": "0.00005",
                    "attestation_valid": True,
                },
            )
            attestation = spend.attestation(budget)
            comments = [
                {
                    "path": "src/a.py", "line": index + 1,
                    "severity": "major", "category": "correctness",
                    "title": f"c{index}", "body": "verified finding",
                    "confidence": 0.9,
                }
                for index in range(count)
            ]
            records.append({
                "repo": entry["repo"], "number": entry["number"],
                "status": "ok", "title": "offline Week-3.5 fixture",
                "model": "gpt-6-luna", "min_confidence": 0.5,
                "reasoning": "medium", "repo_base_sha": refs["base_sha"],
                "repo_head_sha": refs["head_sha"], "benchmark_run": run_identity,
                "repo_context_requested": int(repo_context),
                "repo_context_retrieved": int(repo_context),
                "engine_comments": comments,
                "matched": [
                    {"comment": comment, "issue_id": f"g{index}"}
                    for index, comment in enumerate(comments[:matched_count])
                ],
                "gt_issues": [
                    {
                        "id": f"g{index}", "kind": "line", "line": index + 1,
                        "severity": "major", "title": f"g{index}",
                        "description": "fixture finding",
                        "files": ["src/a.py"] if index < matched_count else ["other.py"],
                        "matched": index < matched_count,
                    }
                    for index in range(count)
                ],
                "metrics": {
                    "engine_comments": count, "matched": matched_count, "nits": 0,
                    "gt_issues": count, "matched_gt": matched_count,
                    "precision": matched_count / count,
                    "recall": matched_count / count,
                },
                "spend_attestation": attestation,
            })
        results_path = iterations / f"{run_tag}-complete.jsonl"
        results_path.write_text("".join(json.dumps(row) + "\n" for row in records))
        previous_ledger_path = benchmark_runner.DEFAULT_BENCHMARK_SPEND_DB
        benchmark_runner.DEFAULT_BENCHMARK_SPEND_DB = ledger_path
        try:
            score_store.ingest(results_path, run_tag, db)
        finally:
            benchmark_runner.DEFAULT_BENCHMARK_SPEND_DB = previous_ledger_path
        pair_verdicts = []
        for record in records:
            fingerprint = record_fingerprint(record)
            for index, pair in enumerate(record["matched"]):
                pair_verdicts.append({
                    "repo": record["repo"], "number": record["number"],
                    "record_fingerprint": fingerprint, "comment_index": index,
                    "issue_id": pair["issue_id"], "repo_base_sha": refs["base_sha"],
                    "repo_head_sha": refs["head_sha"], "verdict": "same",
                    "evidence": "Offline fixture pair is the same finding.",
                })
        pair_path = iterations / f"{run_tag}-match-verdicts.jsonl"
        pair_path.write_text("".join(json.dumps(row) + "\n" for row in pair_verdicts))
        score_store.ingest_match_adjudications(pair_path, run_tag, db)
        blind_path = iterations / f"{run_tag}-blind-verdicts.jsonl"
        blind_rows = []
        for record in records:
            fingerprint = record_fingerprint(record)
            for index in range(len(record["matched"]), len(record["engine_comments"])):
                comment = record["engine_comments"][index]
                blind_rows.append({
                    "repo": record["repo"], "number": record["number"],
                    "title": comment["title"], "record_fingerprint": fingerprint,
                    "comment_index": index, "repo_base_sha": refs["base_sha"],
                    "repo_head_sha": refs["head_sha"],
                    "verdict": "tp" if arm_passes else "noise",
                    "evidence": "Offline fixture source verification.",
                })
        blind_path.write_text("".join(json.dumps(row) + "\n" for row in blind_rows))
        score_store.ingest_adjudications(blind_path, run_tag, db)


@pytest.mark.parametrize("mode", ["query-error", "version-collision"])
def test_week35_protocol_preflight_fails_closed_on_query_error_or_collision(
    tmp_path, mode
):
    text = PLAN.read_text()
    section = text.split(
        "#### Week 3.5 experiment: fixed protocol and spend gate", 1
    )[1]
    match = re.search(r"```bash\n(.*?)```", section, re.S)
    assert match

    (tmp_path / "eval").symlink_to(REPO / "eval")
    for package in ("delivery", "engine", "ingest"):
        (tmp_path / package).symlink_to(REPO / package)
    iterations = tmp_path / "data" / "iterations"
    iterations.mkdir(parents=True)
    entries = [{
        "repo": "o/r", "number": 1,
        "base_sha": "b" * 40, "head_sha": "c" * 40,
    }]
    (iterations / "week35-keys.jsonl").write_text(
        json.dumps({"repo": "o/r", "number": 1}) + "\n"
    )
    (iterations / "week35-pinned-manifest.jsonl").write_text(
        json.dumps(entries[0]) + "\n"
    )
    if mode == "version-collision":
        with sqlite3.connect(tmp_path / "data" / "scores.db") as conn:
            conn.execute(
                "CREATE TABLE scoring_versions ("
                "version TEXT PRIMARY KEY, source TEXT NOT NULL, "
                "ingested_at TEXT NOT NULL, records INTEGER NOT NULL)"
            )
            conn.execute(
                "INSERT INTO scoring_versions VALUES (?, ?, ?, ?)",
                ("week35-openai-prompt-v2", "existing", "now", 1),
            )
            conn.executemany(
                "INSERT INTO scoring_versions VALUES (?, ?, ?, ?)",
                (
                    (f"zz-version-{index:05d}", "bulk", "now", 0)
                    for index in range(50000)
                ),
            )

    ledger_path = tmp_path / ".benchmark-spend.sqlite3"
    previous_ledger = benchmark_runner.DEFAULT_BENCHMARK_SPEND_DB
    benchmark_runner.DEFAULT_BENCHMARK_SPEND_DB = ledger_path
    try:
        benchmark_runner._ensure_benchmark_spend_ledger()
        ledger = DeliveryStore(ledger_path)
        for experiment_id, cap in (
            ("week35-v1", "40.00"),
            ("week35-openai-v1", "39.34"),
        ):
            ledger.register_spend_cap(experiment_id, cap)
        with sqlite3.connect(ledger_path) as conn:
            benchmark_runner._ensure_benchmark_experiment_table(conn)
            for experiment_id in ("week35-v1", "week35-openai-v1"):
                conn.execute(
                    "INSERT INTO benchmark_spend_experiments "
                    "(experiment_id, scope_sha256, status) VALUES (?, ?, 'open')",
                    (experiment_id, "a" * 64),
                )
                conn.execute(
                    "INSERT INTO benchmark_spend_experiment_caps VALUES (?, ?)",
                    (experiment_id, experiment_id),
                )
    finally:
        benchmark_runner.DEFAULT_BENCHMARK_SPEND_DB = previous_ledger

    stub = tmp_path / "stubpy"
    stub.write_text(
        W35_STUB.replace("@@VENV_PY@@", str(REPO / ".venv" / "bin" / "python"))
        .replace("@@REPO_ROOT@@", str(REPO))
    )
    stub.chmod(0o755)
    script = tmp_path / "week35.sh"
    script.write_text(match.group(1).replace(".venv/bin/python", str(stub)))
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "W35_TOTAL_CAP_USD": "39.13",
        "W35_PROVIDER_NAME": "openai",
    }
    if mode == "query-error":
        env["STUB_FAIL_VERSIONS"] = "1"
    result = subprocess.run(
        ["bash", str(script)],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env=env,
    )

    with sqlite3.connect(ledger_path) as conn:
        experiment_statuses = conn.execute(
            "SELECT experiment_id, status FROM benchmark_spend_experiments "
            "ORDER BY experiment_id"
        ).fetchall()
        cap_statuses = conn.execute(
            "SELECT cap_id, status FROM spend_caps ORDER BY cap_id"
        ).fetchall()
    assert experiment_statuses == [
        ("week35-openai-v1", "open"),
        ("week35-v1", "open"),
    ]
    assert cap_statuses == [
        ("week35-openai-v1", "open"),
        ("week35-v1", "open"),
    ]
    assert "offline benchmark fixture:" not in result.stdout
    assert not list(iterations.glob("week35-openai-*-raw.jsonl"))
    if mode == "query-error":
        assert result.returncode == 3
        assert "could not read stored score versions" in result.stderr
    else:
        assert result.returncode == 2
        assert "store version already exists" in result.stderr


def test_week1_runbook_is_historical_not_a_rerunnable_spend_path():
    text = PLAN.read_text()
    section = text.split("**Week 1 —", 1)[1].split("Prompt v5", 1)[0]
    assert "historical" in section.lower()
    assert "eval.benchmark --manifest" not in section


def test_denied_week2_adjudication_has_no_rerunnable_command_block():
    text = PLAN.read_text()
    section = text.split("**Week 2 — archived outcome", 1)[1].split(
        "**Week 3 —", 1
    )[0]
    assert "week2-*-adj/" in section
    assert "Do not inspect or retry" in section
    assert "```bash" not in section


@pytest.mark.parametrize("all_matched", [False, True])
def test_week35_protocol_executes_both_arms_with_real_local_gates(
    tmp_path, all_matched
):
    text = PLAN.read_text()
    section = text.split(
        "#### Week 3.5 experiment: fixed protocol and spend gate", 1
    )[1]
    section = section.split("**Week 3.5 implementation status", 1)[0]
    blocks = re.findall(r"```bash\n(.*?)```", section, re.S)
    assert len(blocks) == 3, "Week 3.5 must stop between adjudication phases"
    assert 'test ! -L "data/iterations/${tag}-${suffix}"' in blocks[0]
    assert 'test ! -L "data/iterations/${tag}-matched-audit"' in blocks[0]
    assert "validate-matched" not in blocks[0]
    assert "adjudicate_worklist.py validate \\\"" not in blocks[1]
    assert "eval.store gates" not in blocks[1]
    assert 'test ! -e "$all_verdicts" && test ! -L "$all_verdicts"' in blocks[2]

    (tmp_path / "eval").symlink_to(REPO / "eval")
    for package in ("delivery", "engine", "ingest"):
        (tmp_path / package).symlink_to(REPO / package)
    (tmp_path / "data").mkdir()
    iterations = tmp_path / "data" / "iterations"
    iterations.mkdir()
    source_entries = [
        json.loads(line)
        for source in (REPO / "eval/sets/weak.jsonl", REPO / "eval/sets/strong.jsonl")
        for line in source.read_text().splitlines()
        if line.strip()
    ]
    pinned_entries = [
        {
            "repo": entry["repo"], "number": entry["number"],
            "base_sha": "b" * 40, "head_sha": "c" * 40,
        }
        for entry in source_entries
    ]
    (iterations / "week35-keys.jsonl").write_text("".join(
        json.dumps({"repo": row["repo"], "number": row["number"]}) + "\n"
        for row in pinned_entries
    ))
    (iterations / "week35-pinned-manifest.jsonl").write_text("".join(
        json.dumps(row) + "\n" for row in pinned_entries
    ))
    old_ledger = tmp_path / ".benchmark-spend.sqlite3"
    previous_ledger = benchmark_runner.DEFAULT_BENCHMARK_SPEND_DB
    benchmark_runner.DEFAULT_BENCHMARK_SPEND_DB = old_ledger
    try:
        old_base_url = "https://openrouter.ai/api/v1"
        old_settings = Settings(
            base_url=old_base_url,
            api_key="test-key",
            model="z-ai/glm-5.3-flash",
            min_confidence=0.5,
            allow_nits=False,
            routes=(Route(
                "openrouter", old_base_url, ("z-ai/glm-5.3-flash",), "test-key"
            ),),
        )
        old_spend = benchmark_runner.BenchmarkSpend(
            experiment_id="week35-v1",
            experiment_budget_usd="40.00",
            run_tag="week35-prompt-v1",
            review_budget_usd="0.50",
            max_completion_tokens=1024,
            manifest_entries=pinned_entries,
            settings=benchmark_runner.pin_benchmark_provider(old_settings, "OpenInference"),
        )
        first = pinned_entries[0]
        old_budget = old_spend.for_pr(
            first["repo"], first["number"],
            {"base_sha": first["base_sha"], "head_sha": first["head_sha"]},
        )
        old_budget.reserve(
            "old-ambiguous-attempt", Decimal("0.20"),
            request_fingerprint="a" * 64,
        )
        old_job_id = old_budget.job_id

        openai_base_url = "https://api.openai.com/v1"
        openai_route = Route(
            "openai", openai_base_url, ("gpt-6-luna",), "test-key"
        )
        openai_settings = Settings(
            base_url=openai_base_url,
            api_key="test-key",
            model="gpt-6-luna",
            min_confidence=0.5,
            allow_nits=False,
            reasoning="medium",
            routes=(openai_route,),
        )
        openai_spend = benchmark_runner.BenchmarkSpend(
            experiment_id="week35-openai-v1",
            experiment_budget_usd="39.34",
            run_tag="week35-openai-prompt-v1",
            review_budget_usd="39.34",
            max_completion_tokens=1024,
            manifest_entries=pinned_entries,
            settings=openai_settings,
        )
        openai_budget = openai_spend.for_pr(
            first["repo"], first["number"],
            {"base_sha": first["base_sha"], "head_sha": first["head_sha"]},
        )
        openai_budget.reserve(
            "openai-ambiguous-attempt", Decimal("0.2054458"),
            request_fingerprint="d" * 64,
        )
        openai_job_id = openai_budget.job_id
    finally:
        benchmark_runner.DEFAULT_BENCHMARK_SPEND_DB = previous_ledger
    stub = tmp_path / "stubpy"
    stub.write_text(
        W35_STUB.replace("@@VENV_PY@@", str(REPO / ".venv" / "bin" / "python"))
        .replace("@@REPO_ROOT@@", str(REPO))
    )
    stub.chmod(0o755)
    script = tmp_path / "week35.sh"
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "W35_TOTAL_CAP_USD": "39.13",
        "W35_PROVIDER_NAME": "openai",
        "STUB_ALL_MATCHED": "true" if all_matched else "false",
    }

    phase_output = []
    for block in blocks:
        script.write_text(block.replace(".venv/bin/python", str(stub)))
        result = subprocess.run(
            ["bash", str(script)], capture_output=True, text=True, cwd=tmp_path, env=env
        )
        assert result.returncode == 0, result.stderr
        assert result.stderr == ""
        phase_output.append(result.stdout)
    stdout = "\n".join(phase_output)

    assert "serving identity consistent: 400 records; 200 PR keys per arm" in stdout
    assert stdout.count("Week 3.5 interim gates for '") == 2
    assert stdout.count("[PASS] true precision >= 0.85") == 2
    assert stdout.count("[PASS] strong-set precision >= 0.809") == 2
    preserved = DeliveryStore(old_ledger)
    assert preserved.spend_attempts(old_job_id)[0]["state"] == "reserved"
    assert preserved.spend_cap_state("week35-v1")["reserved_usd"] == "0.20"
    assert preserved.spend_attempts(openai_job_id)[0]["state"] == "reserved"
    openai_v1_cap = preserved.spend_cap_state("week35-openai-v1")
    assert openai_v1_cap["closed"] is True
    assert openai_v1_cap["reserved_usd"] == "0.2054458"
    for arm in ("prompt", "context"):
        tag = f"week35-openai-{arm}-v2"
        complete = tmp_path / "data" / "iterations" / f"{tag}-complete.jsonl"
        records = [json.loads(line) for line in complete.read_text().splitlines()]
        assert len(records) == 200
        assert all(row["status"] == "ok" for row in records)
        assert all(
            row["spend_attestation"]["experiment_spend"]["limit_usd"] == "39.13"
            for row in records
        )
        assert all(row["model"] == "gpt-6-luna" for row in records)
        assert all(row["spend_attestation"]["provider"] == "openai" for row in records)
        assert all(
            row["spend_attestation"]["quantization"] == "fp16"
            for row in records
        )
        assert all(
            row["metrics"]["matched"] == (10 if all_matched else 9)
            for row in records
        )
        assert (tmp_path / "data" / "iterations" / f"{tag}-matched-audit" / "match-verdicts.jsonl").exists()
        verdicts = tmp_path / "data" / "iterations" / f"{tag}-blind-adjudication" / "all-verdicts.jsonl"
        assert verdicts.exists()
        assert bool(verdicts.read_text()) is (not all_matched)


def test_week35_stub_rejects_provider_pin_drift(tmp_path):
    stub = tmp_path / "stubpy"
    stub.write_text(
        W35_STUB.replace("@@VENV_PY@@", str(REPO / ".venv" / "bin" / "python"))
        .replace("@@REPO_ROOT@@", str(REPO))
    )
    manifest = tmp_path / "manifest.jsonl"
    manifest.write_text(
        json.dumps({"repo": "o/r", "number": 1, "base_sha": "b" * 40, "head_sha": "c" * 40})
        + "\n"
    )
    output = tmp_path / "results.jsonl"
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "REVIEW_MODEL": "gpt-6-luna",
        "W35_PROVIDER_NAME": "openai",
    }

    result = subprocess.run(
        [
            str(REPO / ".venv" / "bin" / "python"), str(stub),
            "-m", "eval.benchmark", "--manifest", str(manifest),
            "--out", str(output), "--experiment-id", "pin-guard-test",
            "--experiment-budget-usd", "1.00", "--run-tag", "pin-guard-test",
            "--provider-only", "wrong-provider",
        ],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env=env,
    )

    assert result.returncode != 0
    assert "provider pin" in result.stderr
    assert not output.exists()


@pytest.mark.parametrize("all_matched", [False, True])
def test_week4_protocol_reaches_full_population_goal_report_offline(
    tmp_path, all_matched
):
    text = PLAN.read_text()
    section = text.split("**Week 4 —", 1)[1].split(
        "### Authorized Week-4 fixed-set", 1
    )[0]
    blocks = re.findall(r"```bash\n(.*?)```", section, re.S)
    assert len(blocks) >= 3, "full-population adjudication must have explicit handoffs"
    assert "while IFS=$' \\t' read -r stored_version _" in blocks[0]
    assert "grep -q" not in blocks[0]
    assert 'test ! -L "$PINNED"' in blocks[0]
    assert 'test ! -L "$BLIND_DIR"' in blocks[0]
    assert "validate-matched" not in blocks[0]
    assert 'test ! -e "$ALL_VERDICTS" && test ! -L "$ALL_VERDICTS"' in blocks[2]

    for package in ("eval", "delivery", "engine", "ingest"):
        (tmp_path / package).symlink_to(REPO / package)
    data = tmp_path / "data"
    data.mkdir()
    (data / "manifest.jsonl").write_text("".join(
        json.dumps({"repo": "o/r", "number": number}) + "\n"
        for number in (1, 2)
    ))
    corpus_identity = tmp_path / "synthetic-corpus-identity.json"
    corpus_identity.write_text(
        json.dumps({
            "name": "synthetic-two-pr-test-corpus",
            **keyset_identity([("o/r", 1), ("o/r", 2)]),
        }) + "\n"
    )
    _seed_passing_week35_results(tmp_path)
    stub = tmp_path / "stubpy"
    stub.write_text(
        W35_STUB.replace("@@VENV_PY@@", str(REPO / ".venv" / "bin" / "python"))
        .replace("@@REPO_ROOT@@", str(REPO))
    )
    stub.chmod(0o755)
    script = tmp_path / "week4.sh"
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "W4_TOTAL_CAP_USD": "2.00",
        "W4_PROVIDER_NAME": "openai",
        "W4_REPO_CONTEXT": "true",
        "W35_PROVIDER_NAME": "openai",
        "STUB_ALL_MATCHED": "true" if all_matched else "false",
    }

    phase_output = []
    phase_errors = []
    phase_status = []
    for block in blocks[:3]:
        script.write_text(
            block.replace(".venv/bin/python", str(stub)).replace(
                "eval/full_corpus_identity.json", str(corpus_identity)
            )
        )
        result = subprocess.run(
            ["bash", str(script)], capture_output=True, text=True, cwd=tmp_path, env=env
        )
        phase_status.append(result.returncode)
        phase_output.append(result.stdout)
        phase_errors.append(result.stderr)
    combined_stdout = "\n".join(phase_output)
    combined_stderr = "\n".join(phase_errors)

    # The synthetic full manifest intentionally does not cover the fixed
    # production weak/strong sets; the interim gate fails, but the final-goal
    # report is exact for the synthetic population and is itself executable.
    assert phase_status == [0, 0, 1], combined_stderr
    assert all(not error.strip() for error in phase_errors)
    assert "final goals for 'week4-full-v1': met (population 2/2" in combined_stdout
    assert "final true precision >= 0.90: 1.000" in combined_stdout
    expected_recall = "1.000" if all_matched else "0.900"
    assert f"final corpus recall >= 0.15: {expected_recall}" in combined_stdout
    assert "final blind-adjudicated noise < 0.10: 0.000" in combined_stdout
    verdicts = (
        tmp_path / "data" / "iterations" / "week4-full-v1-blind-adjudication"
        / "all-verdicts.jsonl"
    )
    assert verdicts.exists()
    assert bool(verdicts.read_text()) is (not all_matched)


def test_week4_protocol_refuses_scaleup_without_week35_gate_results(tmp_path):
    text = PLAN.read_text()
    section = text.split("**Week 4 —", 1)[1]
    match = re.search(r"```bash\n(.*?)```", section, re.S)
    assert match, "Week 4 must document its prerequisite check"

    for package in ("eval", "delivery", "engine", "ingest"):
        (tmp_path / package).symlink_to(REPO / package)
    data = tmp_path / "data"
    data.mkdir()
    (data / "manifest.jsonl").write_text("".join(
        json.dumps({"repo": "o/r", "number": number}) + "\n"
        for number in (1, 2)
    ))
    stub = tmp_path / "stubpy"
    stub.write_text(
        W35_STUB.replace("@@VENV_PY@@", str(REPO / ".venv" / "bin" / "python"))
        .replace("@@REPO_ROOT@@", str(REPO))
    )
    stub.chmod(0o755)
    script = tmp_path / "week4.sh"
    script.write_text(match.group(1).replace(".venv/bin/python", str(stub)))
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "W4_TOTAL_CAP_USD": "2.00",
        "W4_PROVIDER_NAME": "openai",
        "W4_REPO_CONTEXT": "true",
        "W35_PROVIDER_NAME": "openai",
    }

    result = subprocess.run(
        ["bash", str(script)], capture_output=True, text=True, cwd=tmp_path, env=env
    )

    assert result.returncode != 0
    assert "offline benchmark fixture:" not in result.stdout
    assert not (tmp_path / "data" / "iterations" / "week4-full-v1-raw.jsonl").exists()


def test_week4_protocol_refuses_selected_arm_when_only_other_arm_passes(tmp_path):
    text = PLAN.read_text()
    section = text.split("**Week 4 —", 1)[1]
    match = re.search(r"```bash\n(.*?)```", section, re.S)
    assert match

    for package in ("eval", "delivery", "engine", "ingest"):
        (tmp_path / package).symlink_to(REPO / package)
    data = tmp_path / "data"
    data.mkdir()
    (data / "manifest.jsonl").write_text("".join(
        json.dumps({"repo": "o/r", "number": number}) + "\n"
        for number in (1, 2)
    ))
    _seed_passing_week35_results(tmp_path, failing_arm="context")
    stub = tmp_path / "stubpy"
    stub.write_text(
        W35_STUB.replace("@@VENV_PY@@", str(REPO / ".venv" / "bin" / "python"))
        .replace("@@REPO_ROOT@@", str(REPO))
    )
    stub.chmod(0o755)
    script = tmp_path / "week4.sh"
    script.write_text(match.group(1).replace(".venv/bin/python", str(stub)))
    env = {
        "PATH": os.environ["PATH"], "HOME": str(tmp_path),
        "W4_TOTAL_CAP_USD": "2.00", "W4_PROVIDER_NAME": "openai",
        "W4_REPO_CONTEXT": "true", "W35_PROVIDER_NAME": "openai",
    }

    result = subprocess.run(
        ["bash", str(script)], capture_output=True, text=True, cwd=tmp_path, env=env
    )

    assert result.returncode == 2, result.stderr
    assert "NO_PASS: selected context arm did not pass" in result.stderr
    assert "offline benchmark fixture:" not in result.stdout
    assert not (tmp_path / "data" / "iterations" / "week4-full-v1-raw.jsonl").exists()


def test_week4_preflight_rejects_results_different_from_stored_gate_version(tmp_path):
    text = PLAN.read_text()
    section = text.split("**Week 4 —", 1)[1]
    match = re.search(r"```bash\n(.*?)```", section, re.S)
    assert match

    for package in ("eval", "delivery", "engine", "ingest"):
        (tmp_path / package).symlink_to(REPO / package)
    data = tmp_path / "data"
    data.mkdir()
    (data / "manifest.jsonl").write_text("".join(
        json.dumps({"repo": "o/r", "number": number}) + "\n"
        for number in (1, 2)
    ))
    _seed_passing_week35_results(tmp_path)
    results = data / "iterations" / "week35-openai-context-v2-complete.jsonl"
    records = [json.loads(line) for line in results.read_text().splitlines()]
    records[0]["title"] = "edited after scoring"
    results.write_text("".join(json.dumps(row) + "\n" for row in records))
    stub = tmp_path / "stubpy"
    stub.write_text(
        W35_STUB.replace("@@VENV_PY@@", str(REPO / ".venv" / "bin" / "python"))
        .replace("@@REPO_ROOT@@", str(REPO))
    )
    stub.chmod(0o755)
    script = tmp_path / "week4.sh"
    script.write_text(match.group(1).replace(".venv/bin/python", str(stub)))
    env = {
        "PATH": os.environ["PATH"], "HOME": str(tmp_path),
        "W4_TOTAL_CAP_USD": "2.00", "W4_PROVIDER_NAME": "openai",
        "W4_REPO_CONTEXT": "true", "W35_PROVIDER_NAME": "openai",
    }

    result = subprocess.run(
        ["bash", str(script)], capture_output=True, text=True, cwd=tmp_path, env=env
    )

    assert result.returncode == 3, result.stderr
    assert "stored version 'week35-openai-context-v2' does not exactly match" in result.stderr
    assert "offline benchmark fixture:" not in result.stdout
    assert not (tmp_path / "data" / "iterations" / "week4-full-v1-raw.jsonl").exists()


def test_week35_preflight_no_pass_does_not_mutate_score_or_spend_stores(
    tmp_path, monkeypatch
):
    _seed_passing_week35_results(tmp_path, failing_arm="context")
    ledger = tmp_path / ".benchmark-spend.sqlite3"
    monkeypatch.setattr(benchmark_runner, "DEFAULT_BENCHMARK_SPEND_DB", ledger)
    score_db = tmp_path / "data" / "scores.db"
    pinned = tmp_path / "data" / "iterations" / "week35-pinned-manifest.jsonl"

    with sqlite3.connect(ledger) as conn:
        conn.execute("PRAGMA journal_mode=DELETE")
    with sqlite3.connect(score_db) as conn:
        conn.execute("DROP INDEX idx_prs_version")

    def snapshot(path):
        with sqlite3.connect(path) as conn:
            schema = conn.execute(
                "SELECT type, name, sql FROM sqlite_master "
                "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
            ).fetchall()
            tables = [name for kind, name, _ in schema if kind == "table"]
            rows = {
                name: conn.execute(f'SELECT * FROM "{name}" ORDER BY rowid').fetchall()
                for name in tables
            }
            journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        return journal_mode, schema, rows

    before_score = snapshot(score_db)
    before_ledger = snapshot(ledger)
    assert before_ledger[0] == "delete"

    result = score_store.week35_preflight(
        score_db,
        prompt_version="week35-openai-prompt-v2",
        context_version="week35-openai-context-v2",
        prompt_results=tmp_path / "data/iterations/week35-openai-prompt-v2-complete.jsonl",
        context_results=tmp_path / "data/iterations/week35-openai-context-v2-complete.jsonl",
        manifest_path=pinned,
        sets_dir=REPO / "eval/sets",
        selected_arm="context",
        expected_model="gpt-6-luna",
        expected_provider="openai",
        expected_experiment_id="week35-openai-v2",
        expected_cap_usd="39.13",
    )

    assert result == 2
    after_score = snapshot(score_db)
    after_ledger = snapshot(ledger)
    assert (after_score, after_ledger) == (before_score, before_ledger)


def test_week4_protocol_stops_when_version_store_query_fails(tmp_path):
    text = PLAN.read_text()
    section = text.split("**Week 4 —", 1)[1]
    match = re.search(r"```bash\n(.*?)```", section, re.S)
    assert match

    for package in ("eval", "delivery", "engine", "ingest"):
        (tmp_path / package).symlink_to(REPO / package)
    data = tmp_path / "data"
    data.mkdir()
    (data / "manifest.jsonl").write_text("".join(
        json.dumps({"repo": "o/r", "number": number}) + "\n"
        for number in (1, 2)
    ))
    _seed_passing_week35_results(tmp_path)
    stub = tmp_path / "stubpy"
    stub.write_text(
        W35_STUB.replace("@@VENV_PY@@", str(REPO / ".venv" / "bin" / "python"))
        .replace("@@REPO_ROOT@@", str(REPO))
    )
    stub.chmod(0o755)
    script = tmp_path / "week4.sh"
    script.write_text(match.group(1).replace(".venv/bin/python", str(stub)))
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "W4_TOTAL_CAP_USD": "2.00",
        "W4_PROVIDER_NAME": "openai",
        "W4_REPO_CONTEXT": "true",
        "W35_PROVIDER_NAME": "openai",
        "STUB_FAIL_VERSIONS": "1",
    }

    result = subprocess.run(
        ["bash", str(script)], capture_output=True, text=True, cwd=tmp_path, env=env
    )

    assert result.returncode != 0
    assert "could not read stored score versions" in result.stderr
    assert "offline benchmark fixture:" not in result.stdout
    assert not (tmp_path / "data/iterations/week4-full-pinned-manifest.jsonl").exists()
    assert not (tmp_path / "data/iterations/week4-full-v1-raw.jsonl").exists()


def test_week4_manifest_hash_guard_rejects_same_count_substitution(tmp_path):
    section = PLAN.read_text().split("### Authorized Week-4 fixed-set", 1)[1].split(
        "## Week 5 — repo-context arm", 1
    )[0]
    block_match = re.search(r"```bash\n(.*?)```", section, re.S)
    assert block_match
    block = block_match.group(1)
    digest_match = re.search(r"^W4_MANIFEST_SHA256=([0-9a-f]{64})$", block, re.M)
    assert digest_match
    guard = next(
        line for line in block.splitlines() if line.startswith('test "$(shasum -a 256')
    )
    source_rows = [
        {"repo": "o/r", "number": number, "base_sha": "a" * 40, "head_sha": "b" * 40}
        for number in (1, 2)
    ]
    source_text = "".join(json.dumps(row) + "\n" for row in source_rows)
    digest = hashlib.sha256(source_text.encode()).hexdigest()
    actual = tmp_path / "manifest.jsonl"
    actual.write_text(source_text)

    def run_guard(path):
        script = (
            "set -euo pipefail\n"
            f"MANIFEST={shlex.quote(str(path))}\n"
            f"W4_MANIFEST_SHA256={digest}\n"
            f"{guard}\n"
        )
        return subprocess.run(
            ["bash", "-c", script], capture_output=True, text=True
        )

    assert run_guard(actual).returncode == 0
    rows = [json.loads(line) for line in actual.read_text().splitlines()]
    rows[0]["number"] += 100000
    substituted = tmp_path / "substituted-manifest.jsonl"
    substituted.write_text("".join(json.dumps(row) + "\n" for row in rows))
    assert len(substituted.read_text().splitlines()) == len(source_rows)
    assert run_guard(substituted).returncode != 0


def test_verdict_union_aggregation_uses_atomic_noclobber(tmp_path):
    text = PLAN.read_text()
    w35 = text.split("#### Week 3.5 experiment: fixed protocol and spend gate", 1)[1]
    w35 = w35.split("**Week 3.5 implementation status", 1)[0]
    full = text.split("**Week 4 —", 1)[1].split(
        "### Authorized Week-4 fixed-set", 1
    )[0]
    fixed = text.split("### Authorized Week-4 fixed-set prompt-evidence experiment", 1)[1]
    fixed = fixed.split("## Week 5 — repo-context arm", 1)[0]
    for section in (w35, full, fixed):
        blocks = re.findall(r"```bash\n(.*?)```", section, re.S)
        assert "set -o noclobber" in blocks[2]
        assert "exec 3>" in blocks[2]
        assert ">&3" in blocks[2]
        assert ">> \"$ALL_VERDICTS\"" not in blocks[2]
        assert ">> \"$all_verdicts\"" not in blocks[2]

    destination = tmp_path / "all-verdicts.jsonl"
    target = tmp_path / "missing-target.jsonl"
    destination.symlink_to(target)
    result = subprocess.run(
        ["bash", "-c", 'set -o noclobber; : > "$1"', "bash", str(destination)],
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert destination.is_symlink()
    assert not target.exists()


def test_verdict_union_keeps_open_file_across_symlink_swap(tmp_path):
    text = PLAN.read_text()
    w35 = text.split("#### Week 3.5 experiment: fixed protocol and spend gate", 1)[1]
    w35 = w35.split("**Week 3.5 implementation status", 1)[0]
    full = text.split("**Week 4 —", 1)[1].split(
        "### Authorized Week-4 fixed-set", 1
    )[0]
    fixed = text.split("### Authorized Week-4 fixed-set prompt-evidence experiment", 1)[1]
    fixed = fixed.split("## Week 5 — repo-context arm", 1)[0]
    cases = [
        (w35, "week35-openai-prompt-v2-blind-adjudication"),
        (full, "week4-full-v1-blind-adjudication"),
        (fixed, "week4-prompt-evidence-or-glm53flash-v3-blind-adjudication"),
    ]
    stub = tmp_path / ".venv" / "bin" / "python"
    stub.parent.mkdir(parents=True)
    stub.write_text("#!/bin/sh\nexit 0\n")
    stub.chmod(0o755)

    for index, (section, blind_dir_name) in enumerate(cases):
        blocks = re.findall(r"```bash\n(.*?)```", section, re.S)
        assert len(blocks) >= 3
        blind_dir = tmp_path / "data" / "iterations" / blind_dir_name
        blind_dir.mkdir(parents=True)
        (blind_dir / "shard-01-verdicts.jsonl").write_text("blind-verdict\n")
        if index == 0:
            context_dir = tmp_path / "data" / "iterations" / "week35-openai-context-v2-blind-adjudication"
            context_dir.mkdir(parents=True)
            (context_dir / "shard-01-verdicts.jsonl").write_text("context-verdict\n")
        target = tmp_path / f"protected-target-{index}.jsonl"
        target.write_text("preserve-me\n")
        preserved = tmp_path / f"opened-union-{index}.jsonl"
        race = f'''\nTARGET={shlex.quote(str(target))}
PRESERVED={shlex.quote(str(preserved))}
race_done=0
trap 'if [[ "$BASH_COMMAND" == cat* && "$race_done" -eq 0 ]]; then
  trap - DEBUG
  union_path="${{ALL_VERDICTS:-${{all_verdicts:-}}}}"
  mv "$union_path" "$PRESERVED"
  ln -s "$TARGET" "$union_path"
  race_done=1
fi' DEBUG
'''
        script = tmp_path / f"union-race-{index}.sh"
        script.write_text(race + blocks[2])
        result = subprocess.run(
            ["bash", str(script)],
            capture_output=True,
            text=True,
            cwd=tmp_path,
            env={"PATH": os.environ["PATH"], "HOME": str(tmp_path)},
        )

        assert result.returncode == 0, result.stderr
        assert target.read_text() == "preserve-me\n"
        assert preserved.read_text() == "blind-verdict\n"


def test_week4_fixed_set_final_union_refuses_dangling_symlink(tmp_path):
    text = PLAN.read_text()
    section = text.split("### Authorized Week-4 fixed-set prompt-evidence experiment", 1)[1]
    section = section.split("## Week 5 — repo-context arm", 1)[0]
    blocks = re.findall(r"```bash\n(.*?)```", section, re.S)
    assert len(blocks) == 3
    final_block = blocks[2]
    blind_dir = (
        tmp_path / "data" / "iterations"
        / "week4-prompt-evidence-or-glm53flash-v3-blind-adjudication"
    )
    blind_dir.mkdir(parents=True)
    all_verdicts = blind_dir / "all-verdicts.jsonl"
    target = tmp_path / "missing-verdict-target.jsonl"
    all_verdicts.symlink_to(target)
    script = tmp_path / "final-adjudication.sh"
    script.write_text(final_block)

    result = subprocess.run(
        ["bash", str(script)],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env={"PATH": os.environ["PATH"], "HOME": str(tmp_path)},
    )

    assert result.returncode != 0
    assert all_verdicts.is_symlink()
    assert not target.exists()


def test_week4_fixed_set_protocol_pins_authorized_manifest_and_caps():
    section = PLAN.read_text().split("### Authorized Week-4 fixed-set", 1)[1].split(
        "## Week 5 — repo-context arm", 1
    )[0]
    blocks = re.findall(r"```bash\n(.*?)```", section, re.S)
    assert len(blocks) == 3, "fixed-set run and post-adjudication steps must be executable"
    for commands in blocks:
        syntax = subprocess.run(
            ["bash", "-n"], input=commands, capture_output=True, text=True
        )
        assert syntax.returncode == 0, syntax.stderr
    commands = blocks[0]

    assert "MANIFEST=data/iterations/week35-pinned-manifest.jsonl" in commands
    assert "W4_MANIFEST_SHA256=a34f4a773ccf10d217822d04e902870b7c98f4dd03965511457afc7b5ae384c9" in commands
    assert 'shasum -a 256 "$MANIFEST"' in commands
    assert commands.count("--expected-budget-manifest-sha256") == 3
    assert "W4_CAMPAIGN_CAP_USD=300.00" in commands
    assert "W4_RPC_CAP_USD=0.50" in commands
    assert "--workers 1 --limit 1" in commands
    assert "--workers 1 --limit 200" in commands
    assert "--spend-cap-id \"$CAMPAIGN\"" in commands
    assert "--max-rpc-cost-usd \"$W4_RPC_CAP_USD\"" in commands
    assert "--provider-only \"Sail Research\"" in commands
    assert "--validate-serving \"$COMPLETE\"" in commands
    assert "--all-records --results \"$COMPLETE\"" in commands
    assert "eval.store versions" in commands
    assert commands.index("eval.store versions") < commands.index("eval.benchmark --manifest")
    assert "while IFS=$' \\t' read -r stored_version _" in commands
    assert "grep -q" not in commands
    assert 'test ! -L "$RAW"' in commands
    assert 'test ! -L "$BLIND_DIR"' in commands


def test_week4_fixed_set_refuses_existing_store_version_before_budgeted_run(tmp_path):
    section = PLAN.read_text().split("### Authorized Week-4 fixed-set", 1)[1].split(
        "## Week 5 — repo-context arm", 1
    )[0]
    run_block = re.findall(r"```bash\n(.*?)```", section, re.S)[0]
    for package in ("eval", "delivery", "engine", "ingest"):
        (tmp_path / package).symlink_to(REPO / package)
    data = tmp_path / "data"
    iterations = data / "iterations"
    iterations.mkdir(parents=True)
    manifest = iterations / "week35-pinned-manifest.jsonl"
    rows = [
        {"repo": "o/r", "number": number, "base_sha": "a" * 40, "head_sha": "b" * 40}
        for number in range(1, 201)
    ]
    manifest.write_text("".join(json.dumps(row) + "\n" for row in rows))
    digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
    scores = data / "scores.db"
    with sqlite3.connect(scores) as conn:
        conn.execute(
            "CREATE TABLE scoring_versions (version TEXT PRIMARY KEY, source TEXT NOT NULL, "
            "ingested_at TEXT NOT NULL, records INTEGER NOT NULL)"
        )
        conn.execute(
            "INSERT INTO scoring_versions VALUES (?, ?, ?, ?)",
            ("week4-prompt-evidence-or-glm53flash-v3", "existing", "now", 1),
        )
        conn.executemany(
            "INSERT INTO scoring_versions VALUES (?, ?, ?, ?)",
            (
                (f"zz-version-{index:05d}", "bulk", "now", 0)
                for index in range(50000)
            ),
        )
    stub = tmp_path / "stubpy"
    stub.write_text(
        W35_STUB.replace("@@VENV_PY@@", str(REPO / ".venv" / "bin" / "python"))
        .replace("@@REPO_ROOT@@", str(REPO))
    )
    stub.chmod(0o755)
    script = tmp_path / "week4-fixed.sh"
    script.write_text(
        run_block
        .replace(".venv/bin/python", str(stub))
        .replace("MANIFEST=data/iterations/week35-pinned-manifest.jsonl", f"MANIFEST={manifest}")
        .replace(
            "W4_MANIFEST_SHA256=a34f4a773ccf10d217822d04e902870b7c98f4dd03965511457afc7b5ae384c9",
            f"W4_MANIFEST_SHA256={digest}",
        )
    )
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "NVIDIA_API_KEY": "offline-test-key",
        "W35_PROVIDER_NAME": "nvidia",
    }

    result = subprocess.run(
        ["bash", str(script)], capture_output=True, text=True, cwd=tmp_path, env=env
    )

    assert result.returncode == 2
    assert "score version already exists" in result.stderr
    assert "offline benchmark fixture:" not in result.stdout
    assert not (tmp_path / ".benchmark-spend.sqlite3").exists()
    assert not (iterations / "week4-prompt-evidence-or-glm53flash-v3-raw.jsonl").exists()


def test_week4_fixed_set_refuses_dangling_output_symlink_before_budgeted_run(
    tmp_path,
):
    section = PLAN.read_text().split("### Authorized Week-4 fixed-set", 1)[1].split(
        "## Week 5 — repo-context arm", 1
    )[0]
    run_block = re.findall(r"```bash\n(.*?)```", section, re.S)[0]
    for package in ("eval", "delivery", "engine", "ingest"):
        (tmp_path / package).symlink_to(REPO / package)
    iterations = tmp_path / "data" / "iterations"
    iterations.mkdir(parents=True)
    manifest = iterations / "week35-pinned-manifest.jsonl"
    rows = [
        {"repo": "o/r", "number": number, "base_sha": "a" * 40, "head_sha": "b" * 40}
        for number in range(1, 201)
    ]
    manifest.write_text("".join(json.dumps(row) + "\n" for row in rows))
    digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
    raw_path = iterations / "week4-prompt-evidence-or-glm53flash-v3-raw.jsonl"
    raw_target = tmp_path / "dangling-target.jsonl"
    raw_path.symlink_to(raw_target)
    stub = tmp_path / "stubpy"
    stub.write_text(
        W35_STUB.replace("@@VENV_PY@@", str(REPO / ".venv" / "bin" / "python"))
        .replace("@@REPO_ROOT@@", str(REPO))
    )
    stub.chmod(0o755)
    script = tmp_path / "week4-fixed.sh"
    script.write_text(
        run_block
        .replace(".venv/bin/python", str(stub))
        .replace("MANIFEST=data/iterations/week35-pinned-manifest.jsonl", f"MANIFEST={manifest}")
        .replace(
            "W4_MANIFEST_SHA256=a34f4a773ccf10d217822d04e902870b7c98f4dd03965511457afc7b5ae384c9",
            f"W4_MANIFEST_SHA256={digest}",
        )
    )
    result = subprocess.run(
        ["bash", str(script)],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "W4_TOTAL_CAP_USD": "300.00",
            "W4_PROVIDER_NAME": "nvidia",
            "NVIDIA_API_KEY": "offline-test-key",
        },
    )

    assert result.returncode != 0
    assert "offline benchmark fixture:" not in result.stdout
    assert raw_path.is_symlink()
    assert not raw_target.exists()
    assert not (tmp_path / ".benchmark-spend.sqlite3").exists()


def test_week4_fixed_set_stops_if_store_versions_query_fails(tmp_path):
    section = PLAN.read_text().split("### Authorized Week-4 fixed-set", 1)[1].split(
        "## Week 5 — repo-context arm", 1
    )[0]
    run_block = re.findall(r"```bash\n(.*?)```", section, re.S)[0]
    for package in ("eval", "delivery", "engine", "ingest"):
        (tmp_path / package).symlink_to(REPO / package)
    manifest = tmp_path / "data" / "iterations" / "week35-pinned-manifest.jsonl"
    manifest.parent.mkdir(parents=True)
    manifest_rows = [
        {"repo": "o/r", "number": number, "base_sha": "a" * 40, "head_sha": "b" * 40}
        for number in range(1, 201)
    ]
    manifest.write_text("".join(json.dumps(row) + "\n" for row in manifest_rows))
    digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
    stub = tmp_path / "stubpy"
    stub.write_text(
        W35_STUB.replace("@@VENV_PY@@", str(REPO / ".venv" / "bin" / "python"))
        .replace("@@REPO_ROOT@@", str(REPO))
    )
    stub.chmod(0o755)
    script = tmp_path / "week4-fixed.sh"
    script.write_text(
        run_block
        .replace(".venv/bin/python", str(stub))
        .replace("MANIFEST=data/iterations/week35-pinned-manifest.jsonl", f"MANIFEST={manifest}")
        .replace(
            "W4_MANIFEST_SHA256=a34f4a773ccf10d217822d04e902870b7c98f4dd03965511457afc7b5ae384c9",
            f"W4_MANIFEST_SHA256={digest}",
        )
    )
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "NVIDIA_API_KEY": "offline-test-key",
        "W35_PROVIDER_NAME": "nvidia",
        "STUB_FAIL_VERSIONS": "1",
    }

    result = subprocess.run(
        ["bash", str(script)], capture_output=True, text=True, cwd=tmp_path, env=env
    )

    assert result.returncode == 3
    assert "could not read stored score versions" in result.stderr
    assert "offline benchmark fixture:" not in result.stdout
    assert not (tmp_path / ".benchmark-spend.sqlite3").exists()
    assert not (tmp_path / "data/iterations/week4-prompt-evidence-or-glm53flash-v3-raw.jsonl").exists()


def test_week4_empty_retry_artifact_rejects_symlink_inserted_after_preflight(tmp_path):
    section = PLAN.read_text().split("### Authorized Week-4 fixed-set", 1)[1].split(
        "## Week 5 — repo-context arm", 1
    )[0]
    run_block = re.findall(r"```bash\n(.*?)```", section, re.S)[0]
    assert "set -o noclobber" in run_block
    noclobber = next(
        line for line in run_block.splitlines() if line.strip() == "set -o noclobber"
    )
    create_empty_retries = next(
        line for line in run_block.splitlines() if line.strip() == ': > "$RETRIES"'
    )
    retries = tmp_path / "retries.jsonl"
    target = tmp_path / "protected-retries.jsonl"
    target.write_text("preserve-me\n")
    script = "\n".join([
        "set -euo pipefail",
        noclobber,
        f"RETRIES={shlex.quote(str(retries))}",
        f"TARGET={shlex.quote(str(target))}",
        'test ! -e "$RETRIES" && test ! -L "$RETRIES"',
        'ln -s "$TARGET" "$RETRIES"',
        create_empty_retries,
    ])

    result = subprocess.run(
        ["bash", "-c", script], capture_output=True, text=True
    )

    assert result.returncode != 0
    assert retries.is_symlink()
    assert target.read_text() == "preserve-me\n"
