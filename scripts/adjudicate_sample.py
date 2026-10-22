"""Adjudication sample: random (not first-N) unmatched engine comments.

The report's added-value claim rests on adjudicated true-positive rate.
Sampling the FIRST N unmatched biases toward whichever repo sorts first
in the manifest (ruff). Random selection across repos makes the rate
representative. Prints comments with enough diff context to judge, plus the
record fingerprint and source-comment index required in verdict rows.

    unset PYTHONPATH && .venv/bin/python scripts/adjudicate_sample.py 25 99
    # samples data/results-rescored.jsonl (the corrected scoring) by
    # default; --results data/results-final.jsonl to sample the
    # original (pre-re-scoring) run kept for audit
"""

import argparse
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from eval.comment_match import comment_match_flags, record_fingerprint  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("n", nargs="?", type=int, default=25)
    ap.add_argument("seed", nargs="?", type=int, default=42)
    ap.add_argument("--results", default="data/results-rescored.jsonl")
    args = ap.parse_args()

    p = Path(args.results)
    recs = [json.loads(line) for line in p.read_text().splitlines()
            if line.strip()]

    unmatched = []
    for r in recs:
        comments = r.get("engine_comments", [])
        matched_rows = r.get("matched", [])
        fingerprint = record_fingerprint(r)
        for index, (comment, is_matched) in enumerate(
            zip(comments, comment_match_flags(comments, matched_rows))
        ):
            if not is_matched:
                unmatched.append((r["repo"], r["number"], fingerprint, index, comment))

    random.seed(args.seed)
    sample = random.sample(unmatched, min(args.n, len(unmatched)))

    print(f"total unmatched: {len(unmatched)}, sampling {len(sample)} "
          f"(seed={args.seed}, from {p})\n")
    for i, (repo, number, fingerprint, comment_index, c) in enumerate(sample, 1):
        print(f"--- [{i}] {repo}#{number} {c['path']}:{c['line']} "
              f"[{c['severity']}/{c['category']}, conf {c['confidence']:.2f}]")
        print(
            f"identity: record_fingerprint={fingerprint} comment_index={comment_index}"
        )
        print(f"title: {c['title']}")
        print(f"body: {c['body'][:500]}")
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
