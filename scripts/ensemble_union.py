"""Offline ensemble union analysis over two scored cohort artifacts.

Computes per-model and unioned engine-comment / matched / matched_gt totals by
deduplicating comments on (path, line) and taking the union of GT issue ids
matched by either model. Reuses the match decisions already stored by
score_pr — no re-fetch, no engine change. Reports inline precision
(matched/comments) and detection recall (matched_gt/gt) for each model and the
union, plus how many GT pairs the union recovers that neither model alone did.

    .venv/bin/python scripts/ensemble_union.py A.jsonl B.jsonl
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path


def _by_pr(path: str) -> dict[tuple[str, int], dict]:
    out: dict[tuple[str, int], dict] = {}
    for line in Path(path).read_text().splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        if r.get("status") == "ok":
            out[(r["repo"], r["number"])] = r
    return out


def _comment_key(c: dict) -> tuple[str, int]:
    return (c["path"], c["line"])


def _totals(recs: list[dict]) -> dict:
    comments = matched_comments = matched_gt_ids = gt = 0
    for r in recs:
        gt += r["metrics"]["gt_issues"]
        seen = {_comment_key(m["comment"]) for m in r["matched"]}
        matched_comments += len(seen)
        comments += len(r["engine_comments"])
        matched_gt_ids += sum(1 for g in r["gt_issues"] if g["matched"])
    return {
        "comments": comments,
        "matched_comments": matched_comments,
        "matched_gt": matched_gt_ids,
        "gt": gt,
    }


def _union(a: dict, b: dict, keys: list[tuple[str, int]]) -> list[dict]:
    """Merge two models' comments per PR, dedup by (path,line), union GT hits."""
    merged: list[dict] = []
    for k in keys:
        ra, rb = a[k], b[k]
        by_line: dict[tuple[str, int], dict] = {}
        matched_ids: set[str] = set()
        for r in (ra, rb):
            for c in r["engine_comments"]:
                by_line.setdefault(_comment_key(c), c)
            for m in r["matched"]:
                matched_ids.add(m["issue_id"])
        merged.append({
            "engine_comments": list(by_line.values()),
            "matched": [{"comment": c} for c in by_line.values()
                        if _comment_key(c) in
                        {_comment_key(m["comment"])
                         for r in (ra, rb) for m in r["matched"]}],
            "metrics": {
                "gt_issues": max(ra["metrics"]["gt_issues"],
                                 rb["metrics"]["gt_issues"]),
            },
            # GT ids matched by EITHER model — the union detection.
            "_union_gt": matched_ids,
        })
    return merged


def _union_totals(merged: list[dict]) -> dict:
    comments = matched_comments = matched_gt = gt = 0
    for r in merged:
        comments += len(r["engine_comments"])
        matched_comments += len(r["matched"])
        matched_gt += len(r["_union_gt"])
        gt += r["metrics"]["gt_issues"]
    return {"comments": comments, "matched_comments": matched_comments,
            "matched_gt": matched_gt, "gt": gt}


def _report(name: str, t: dict) -> None:
    c = t["comments"] or 1
    g = t["gt"] or 1
    print(f"{name:14s} comments={t['comments']:4d} "
          f"prec={t['matched_comments']/c:.3f} "
          f"matched_gt={t['matched_gt']:4d} recall={t['matched_gt']/g:.3f} "
          f"(gt={t['gt']})")


def main(a_path: str, b_path: str) -> int:
    a = _by_pr(a_path)
    b = _by_pr(b_path)
    shared = sorted(set(a) & set(b))
    print(f"{len(shared)} PRs scored ok by both models "
          f"(A={len(a)}, B={len(b)})\n")
    _report("A", _totals([a[k] for k in shared]))
    _report("B", _totals([b[k] for k in shared]))
    _report("UNION", _union_totals(_union(a, b, shared)))
    # marginal: GT pairs B adds on PRs where A found nothing
    a_only_gt = sum(1 for k in shared
                    if not any(g["matched"] for g in a[k]["gt_issues"]))
    b_adds = sum(1 for k in shared
                 if not any(g["matched"] for g in a[k]["gt_issues"])
                 and any(g["matched"] for g in b[k]["gt_issues"]))
    print(f"\nPRs where A missed all GT: {a_only_gt}; "
          f"B recovered GT on {b_adds} of them")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:3]))
