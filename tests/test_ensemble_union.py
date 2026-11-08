from scripts.ensemble_union import _by_pr, _union, _union_totals, _totals

import json
from pathlib import Path


def _rec(repo, number, comments, matched_ids, gt):
    matched = [{"comment": c, "issue_id": i}
               for c, i in zip(comments, matched_ids)]
    mset = set(matched_ids)
    return {"repo": repo, "number": number, "status": "ok",
            "engine_comments": comments,
            "matched": matched,
            "gt_issues": [{"id": f"gt{i}", "matched": f"gt{i}" in mset}
                          for i in range(gt)],
            "metrics": {"engine_comments": len(comments),
                        "matched": len(matched_ids),
                        "gt_issues": gt,
                        "matched_gt": len(matched_ids)}}


def test_union_dedups_shared_line_and_unions_gt(tmp_path):
    # A and B both flag a.py:10 matching gt0; B additionally finds b.py:5->gt1.
    a = _rec("o/r", 1, [{"path": "a.py", "line": 10}], ["gt0"], gt=3)
    b = _rec("o/r", 1, [{"path": "a.py", "line": 10},
                        {"path": "b.py", "line": 5}], ["gt0", "gt1"], gt=3)
    fa = tmp_path / "a.jsonl"; fb = tmp_path / "b.jsonl"
    fa.write_text(json.dumps(a) + "\n"); fb.write_text(json.dumps(b) + "\n")
    A, B = _by_pr(str(fa)), _by_pr(str(fb))
    merged = _union(A, B, [("o/r", 1)])
    t = _union_totals(merged)
    assert t["comments"] == 2          # a.py:10 deduped once, b.py:5 once
    assert t["matched_gt"] == 2        # gt0 (both) + gt1 (B only)
    assert t["matched_comments"] == 2  # both union comments matched something
    # Each alone finds fewer GT pairs than the union — complementary detectors.
    assert _totals([a])["matched_gt"] == 1
    assert _totals([b])["matched_gt"] == 2
    assert t["matched_gt"] >= max(_totals([a])["matched_gt"],
                                  _totals([b])["matched_gt"])
