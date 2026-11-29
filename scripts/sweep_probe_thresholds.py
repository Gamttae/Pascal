#!/usr/bin/env python3
"""Compute confidence-threshold metrics from a probe's stored comments.

Unlike a live threshold sweep, this does not rerun models and cannot change
engine behavior; it only measures the precision/recall tradeoff for saved
outputs. GT must be supplied by the manifest used for that probe.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine.schema import Comment
from eval.ground_truth import GroundTruthIssue
from eval.match import match_all
from gt_composition import classify


def score(rows: list[dict], gt_by_key: dict[tuple[str, int], list[dict]], threshold: float) -> dict:
    comments_total = matched_total = gt_total = fc_total = fc_matched_total = 0
    for row in rows:
        if row.get("status") != "ok":
            continue
        gt = gt_by_key.get((row["repo"], row["number"]), [])
        raw_comments = [
            c for c in row.get("pfma_comments", [])
            if c.get("confidence", 0.0) >= threshold
        ]
        comments = [
            Comment(
                path=c.get("path", ""), line=c.get("line", 0),
                severity=c.get("severity", "nit"), category=c.get("category", "other"),
                title=c.get("title", ""), body=c.get("body", ""),
                confidence=c.get("confidence", 0.0),
            )
            for c in raw_comments
        ]
        issues = [
            GroundTruthIssue(
                pr=0, id=item.get("id", ""), title=item.get("title", ""),
                description=item.get("description", ""), severity=item.get("severity", "nit"),
                candidate_files=set(item.get("files", [])), line=item.get("line"),
            )
            for item in gt
        ]
        pairs = match_all(comments, issues)
        matched_ids = {issue.id for _, issue in pairs}
        finding_ids = {
            item.get("id") for item in gt
            if classify((item.get("title") or "") + " " + (item.get("description") or "")) == "finding"
        }
        comments_total += len(comments)
        matched_total += len(matched_ids)
        gt_total += len(issues)
        fc_total += len(finding_ids)
        fc_matched_total += len(matched_ids & finding_ids)

    return {
        "threshold": threshold,
        "comments": comments_total,
        "matched": matched_total,
        "gt": gt_total,
        "precision": matched_total / comments_total if comments_total else 0.0,
        "recall": matched_total / gt_total if gt_total else 0.0,
        "finding_matched": fc_matched_total,
        "finding_gt": fc_total,
        "finding_recall": fc_matched_total / fc_total if fc_total else 0.0,
        "finding_precision": fc_matched_total / comments_total if comments_total else 0.0,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--probe", type=Path, required=True)
    ap.add_argument("--manifest", type=Path, required=True)
    ap.add_argument("--thresholds", type=float, nargs="+", default=[0.5, 0.55, 0.6, 0.65, 0.7, 0.75, 0.8, 0.85])
    args = ap.parse_args()
    rows = [json.loads(l) for l in args.probe.read_text().splitlines() if l.strip()]
    manifest = [json.loads(l) for l in args.manifest.read_text().splitlines() if l.strip()]
    gt_by_key = {(r["repo"], r["number"]): r["gt_issues"] for r in manifest}
    print("threshold comments matched/GT precision recall finding_recall finding_precision")
    for t in args.thresholds:
        result = score(rows, gt_by_key, t)
        print(
            f"{t:.2f} {result['comments']} {result['matched']}/{result['gt']} "
            f"{result['precision']:.3f} {result['recall']:.3f} "
            f"{result['finding_recall']:.3f} {result['finding_precision']:.3f}"
        )


if __name__ == "__main__":
    sys.exit(main())
