#!/usr/bin/env python3
"""Week 22 cohort: run per_file_multi_agent on the full v13 cohort.

Wraps eval.benchmark as a subprocess so the venv interpreter is used
(the Hermes runtime leaks its own site-packages into PYTHONPATH, which
shadows the venv). pass_mode is exported via REVIEW_PASS_MODE so the
benchmark's Settings.from_env picks it up.

Run:
    unset PYTHONPATH
    .venv/bin/python scripts/week22_cohort.py --manifest data/manifest.jsonl \
        --out data/iterations/week22-cohort-results.jsonl --limit 200 \
        --experiment-id week22-pfma --experiment-budget-usd 50 \
        --run-tag week22-pfma-v11 --max-review-cost-usd 0.50 \
        --provider-only "openrouter"
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description="Week 22 cohort: per_file_multi_agent")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=200)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--max-completion-tokens", type=int, default=1024)
    parser.add_argument("--experiment-id", required=True)
    parser.add_argument("--experiment-budget-usd", type=float, required=True)
    parser.add_argument("--run-tag", required=True)
    parser.add_argument("--max-review-cost-usd", type=float, required=True)
    parser.add_argument("--provider-only", required=True)
    args = parser.parse_args()

    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["REVIEW_PASS_MODE"] = "per_file_multi_agent"
    env["REVIEW_PROMPT_VERSION"] = "v11"

    cmd = [
        sys.executable, "-u", "-m", "eval.benchmark",
        "--manifest", str(args.manifest),
        "--out", str(args.out),
        "--workers", str(args.workers),
        "--limit", str(args.limit),
        "--max-completion-tokens", str(args.max_completion_tokens),
        "--experiment-id", args.experiment_id,
        "--experiment-budget-usd", str(args.experiment_budget_usd),
        "--run-tag", args.run_tag,
        "--max-review-cost-usd", str(args.max_review_cost_usd),
        "--provider-only", args.provider_only,
    ]
    print(f"Running: {' '.join(cmd)}", flush=True)
    print(f"  REVIEW_PASS_MODE=per_file_multi_agent REVIEW_PROMPT_VERSION=v11", flush=True)
    rc = subprocess.call(cmd, env=env)
    print(f"exit code: {rc}", flush=True)
    sys.exit(rc)


if __name__ == "__main__":
    main()
