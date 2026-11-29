#!/usr/bin/env python3
"""Build a GT-bearing cohort manifest from the v13 cohort results.

The v13 results file (data/iterations/week15-cohort-v13-glm-low-conf05-v9.jsonl)
already carries the human ground-truth comments per PR, which is exactly the
GT denominator a recall/precision cohort needs. This writes the (repo, number,
gt_issues) subset as a probe-shaped manifest so scripts/week22_cohort_nb.py and
scripts/week22_probe.py can score against it.

    unset PYTHONPATH && .venv/bin/python scripts/build_gt_manifest.py \
        --out data/iterations/week22-gt-manifest.jsonl
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SOURCE = Path("data/iterations/week15-cohort-v13-glm-low-conf05-v9.jsonl")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source", type=Path, default=SOURCE)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--limit", type=int, default=None)
    args = ap.parse_args()

    rows = [json.loads(l) for l in args.source.read_text().splitlines() if l.strip()]
    ok = [r for r in rows if r.get("status") == "ok" and r.get("gt_issues")]
    if args.limit is not None:
        ok = ok[: args.limit]

    entries = [
        {"repo": r["repo"], "number": r["number"], "gt_issues": r["gt_issues"]}
        for r in ok
    ]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w") as f:
        for e in entries:
            f.write(json.dumps(e) + "\n")

    total_gt = sum(len(e["gt_issues"]) for e in entries)
    print(f"wrote {len(entries)} PRs ({total_gt} GT issues) to {args.out}")


if __name__ == "__main__":
    sys.exit(main())
