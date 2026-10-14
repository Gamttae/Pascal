"""Adjudication sample: random (not first-N) unmatched engine comments.

The report's added-value claim rests on adjudicated true-positive rate.
Sampling the FIRST N unmatched biases toward whichever repo sorts first
in the manifest (ruff). Random selection across repos makes the rate
representative. Prints comments with enough diff context to judge.
"""
import json
import random
import sys
from pathlib import Path

p = Path(__file__).resolve().parent.parent / "data/results-final.jsonl"
recs = [json.loads(l) for l in p.read_text().splitlines() if l.strip()]

unmatched = []
for r in recs:
    matched_titles = {mc["comment"]["title"] for mc in r.get("matched", [])}
    for c in r.get("engine_comments", []):
        if c["title"] not in matched_titles:
            unmatched.append((r["repo"], r["number"], c))

n = int(sys.argv[1]) if len(sys.argv) > 1 else 25
seed = int(sys.argv[2]) if len(sys.argv) > 2 else 42
random.seed(seed)
sample = random.sample(unmatched, min(n, len(unmatched)))

print(f"total unmatched: {len(unmatched)}, sampling {len(sample)} (seed={seed})\n")
for i, (repo, number, c) in enumerate(sample, 1):
    print(f"--- [{i}] {repo}#{number} {c['path']}:{c['line']} "
          f"[{c['severity']}/{c['category']}, conf {c['confidence']:.2f}]")
    print(f"title: {c['title']}")
    print(f"body: {c['body'][:500]}")
    print()
