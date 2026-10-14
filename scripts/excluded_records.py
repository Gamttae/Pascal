#!/usr/bin/env python3
"""Print the model-substituted records excluded from the final benchmark.

After the project's .env was rewritten mid-run (OpenRouter key removed,
NVIDIA key added), the engine's fallback chain silently answered some
requests with nvidia/nemotron-3-ultra-550b-a55b:free while the records
still reported model=z-ai/glm-5.3-flash (the field records the
configured primary, not the answering route). The cache is keyed per
model id, so the substitution is detectable by recomputing a record's
cache key under the substitute's model id: a hit means that model
served the PR.

Contamination is only possible for records appended AFTER the .env
rewrite — every earlier record predates the route-chain change and was
served by the single OpenRouter route — so the check windows on the
tail of the append-only results file (default 50 records; raise with
--window if the rewrite boundary is unknown). Analysis-time exclusion:
the raw results file is never mutated. Reads only.

    unset PYTHONPATH && .venv/bin/python scripts/excluded_records.py
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

# Running this file directly puts scripts/ on sys.path, not the repo root —
# bootstrap so the engine/eval/ingest packages resolve.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine.prompt import PROMPT_VERSION, build_messages
from ingest.pull_requests import fetch_pr

SUBSTITUTE = "nvidia/nemotron-3-ultra-550b-a55b:free"
REASONING = "medium"


def cache_key(model: str, messages: list[dict]) -> str:
    payload = json.dumps(messages, sort_keys=True)
    return hashlib.sha1(
        f"{model}::{PROMPT_VERSION}::{REASONING}::{payload}".encode()).hexdigest()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--results", default="data/results-final.jsonl")
    ap.add_argument("--window", type=int, default=50,
                    help="check only the last N records (append-order tail)")
    args = ap.parse_args(argv)

    cache = {p.name for p in Path("data/cache").glob("*.json")}
    lines = [l for l in Path(args.results).read_text().splitlines() if l.strip()]
    tail = lines[-args.window:]
    excluded = []
    for line in tail:
        rec = json.loads(line)
        pr = fetch_pr(rec["repo"], rec["number"])
        messages = build_messages(pr.get("title", ""), pr.get("body") or "",
                                  pr.get("files", []))
        if f"{cache_key(SUBSTITUTE, messages)}.json" in cache:
            excluded.append((rec["repo"], rec["number"]))
    for repo, number in excluded:
        print(f"{repo}#{number}")
    print(f"{len(excluded)} of last {len(tail)} records served by {SUBSTITUTE}",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
