#!/usr/bin/env python3
"""Classify human review comments: findings vs discussion.

Regex classifier over each ground-truth issue's title+description.
Finding signals: GitHub suggestion blocks, imperative fix language,
bug vocabulary. Discussion signals: questions, opinions, nits.

The composition split matters because recall against all human
comments is structurally deflated by discussion — only finding-class
comments are a fair recall denominator. This script is the single
source of that split for the reports; keep it in the repo so the
numbers are reproducible (the earlier numbers came from a scratch
script pinned to superseded smoke results, which is how the reports
drifted).

    unset PYTHONPATH && .venv/bin/python scripts/gt_composition.py
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

RESULTS = Path("data/results-rescored.jsonl")  # the corrected scoring;
# results-final.jsonl is the pre-fix scoring kept for audit

SUGGESTION_RE = re.compile(r"```suggestion", re.I)
BUG_WORDS_RE = re.compile(
    r"\b(bug|wrong|incorrect|breaks?|fails?|crash|leak|race|data loss|"
    r"should be|must be|needs? to|will (?:not|never)|does not|doesn't|"
    r"missing|forgot|regression|vulnerab|security|overflow|deadlock)\b", re.I)
QUESTION_RE = re.compile(r"\?\s*$")
OPINION_RE = re.compile(
    r"\b(i think|i'd|i would|imo|imho|prefer|not sure|sounds good|"
    r"no strong opinion|either'?s fine|nit:)\b", re.I)


def classify(text: str) -> str:
    t = (text or "").strip()
    if SUGGESTION_RE.search(t) or BUG_WORDS_RE.search(t):
        return "finding"
    if QUESTION_RE.search(t):
        return "question"
    if OPINION_RE.search(t):
        return "opinion"
    return "other"


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--results", default=str(RESULTS),
                    help="results JSONL to classify (default: "
                         "data/results-rescored.jsonl, the corrected "
                         "scoring; results-final.jsonl is the pre-fix "
                         "scoring kept for audit)")
    args = ap.parse_args(argv)
    recs = [json.loads(line) for line in Path(args.results).read_text().splitlines() if line.strip()]
    ok = [r for r in recs if r.get("status") == "ok"]
    counts: Counter[str] = Counter()
    matched: Counter[str] = Counter()
    total = 0
    for r in ok:
        for i in r.get("gt_issues", []):
            total += 1
            kind = classify(i.get("title", "") + " " + i.get("description", ""))
            counts[kind] += 1
            if i.get("matched"):
                matched[kind] += 1
    print(f"scored PRs: {len(ok)}, total human comments: {total}")
    for k in ("finding", "question", "opinion", "other"):
        v = counts[k]
        print(f"  {k}: {v} ({v / total * 100:.0f}%)")
    f, fm = counts["finding"], matched["finding"]
    if f:
        print(f"\nfinding-class recall: {fm}/{f} = {fm / f:.3f}")
    print(f"all-comments recall:  {sum(matched.values())}/{total} = "
          f"{sum(matched.values()) / total:.3f}" if total else "")
    return 0


if __name__ == "__main__":
    sys.exit(main())
