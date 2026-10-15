#!/usr/bin/env python3

"""Verify no record in the results file was served by a substituted model.

After the project's .env was rewritten mid-run (OpenRouter key removed,
NVIDIA key added), the engine's fallback chain could answer requests
with nvidia/nemotron-3-ultra-550b-a55b:free while the records still
reported model=z-ai/glm-5.3-flash (the field records the configured
primary, not the answering route). The cache is keyed per model id, so
a record's messages were also cached under the substitute's id whenever
the substitute ever saw them.

Key existence alone is NOT proof of contamination — a stale
substitute-keyed entry (a probe, an earlier run) fires on records the
primary actually served. The sound test compares content: parse the
substitute's cached response, apply the record's own confidence gate,
and check whether the result equals the record's engine comments — and
that the primary's cached response does NOT. A record is reported only
when the substitute's response is the one the record carries.

Reads only; never mutates the results file or the cache. A full scan
re-fetches every PR from GitHub to rebuild cache keys (~3 gh calls per
PR, rate-guarded); --window N checks only the last N records for speed.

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
from engine.reviewer import parse_findings, to_comment
from eval.benchmark import _comment_dict
from ingest.pull_requests import fetch_pr

SUBSTITUTE = "nvidia/nemotron-3-ultra-550b-a55b:free"
PRIMARY = "z-ai/glm-5.3-flash"
REASONING = "medium"


def cache_key(model: str, messages: list[dict]) -> str:
    payload = json.dumps(messages, sort_keys=True)
    return hashlib.sha1(
        f"{model}::{PROMPT_VERSION}::{REASONING}::{payload}".encode()).hexdigest()


def _gated_comments(cache_file: Path, min_confidence: float) -> list[dict] | None:
    """The comments a cached response yields under the record's own gate,
    or None when the entry is absent/unparseable."""
    if not cache_file.exists():
        return None
    content = json.loads(cache_file.read_text())["content"]
    comments = [c for c in (to_comment(d) for d in parse_findings(content)) if c]
    return [_comment_dict(c) for c in comments if c.confidence >= min_confidence]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--results", default="data/results-rescored.jsonl",
                    help="results JSONL to audit (default: "
                         "data/results-rescored.jsonl, the corrected "
                         "scoring; results-final.jsonl is the pre-fix "
                         "scoring kept for audit)")
    ap.add_argument("--window", type=int, default=0,
                    help="check only the last N records (0 = whole file)")
    args = ap.parse_args(argv)

    cache_dir = Path("data/cache")
    lines = [line for line in Path(args.results).read_text().splitlines() if line.strip()]
    if args.window:
        lines = lines[-args.window:]
    excluded, undetermined = [], []
    for line in lines:
        rec = json.loads(line)
        pr = fetch_pr(rec["repo"], rec["number"])
        messages = build_messages(pr.get("title", ""), pr.get("body") or "",
                                  pr.get("files", []))
        gate = rec.get("min_confidence", 0.0)
        substitute = _gated_comments(
            cache_dir / f"{cache_key(SUBSTITUTE, messages)}.json", gate)
        primary = _gated_comments(
            cache_dir / f"{cache_key(PRIMARY, messages)}.json", gate)
        record_comments = rec.get("engine_comments", [])
        if substitute is not None and substitute == record_comments \
                and primary != record_comments:
            excluded.append((rec["repo"], rec["number"]))
        elif substitute is None and primary is None:
            undetermined.append((rec["repo"], rec["number"]))
    for repo, number in excluded:
        print(f"{repo}#{number}")
    print(f"{len(excluded)} of {len(lines)} records served by {SUBSTITUTE}"
          f" (content-verified; {len(undetermined)} undetermined — no cache"
          f" entries survive)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
