#!/usr/bin/env python3
"""Segment GT issues into finding-class vs discussion using gt_composition classifier.

Outputs a JSONL mapping of PR#issue_id -> classification for reproducible evaluation.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.gt_composition import classify as classify_gt_issue


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", default="data/iterations/week15-cohort-v13-glm-low-conf05-v9.jsonl",
                    help="Input cohort JSONL with gt_issues")
    ap.add_argument("--output", default="data/iterations/week19-gt-segmentation.jsonl",
                    help="Output segmentation JSONL")
    args = ap.parse_args(argv)

    records = []
    for line in Path(args.input).read_text().strip().splitlines():
        if line.strip():
            records.append(json.loads(line))

    segmentation = {}
    for r in records:
        pr_key = f"{r['repo']}#{r['number']}"
        for gt in r.get("gt_issues", []):
            text = (gt.get("title", "") or "") + " " + (gt.get("description", "") or "")
            cls = classify_gt_issue(text)
            key = f"{pr_key}:{gt['id']}"
            segmentation[key] = {
                "repo": r["repo"],
                "number": r["number"],
                "issue_id": gt["id"],
                "classification": cls,
                "title": gt.get("title", ""),
            }

    Path(args.output).write_text(
        "\n".join(json.dumps(v) for v in segmentation.values()) + "\n"
    )
    print(f"Segmented {len(segmentation)} issues -> {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())