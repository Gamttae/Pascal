"""TDD for probe matching: the probe's match_comments must agree with
eval/match.py, not use a looser rule that inflates matched counts.

The Week 19 probe used to match any engine comment on any touched file when
gt.line is None, which made v11 look worse than v9. The fix delegates to
eval/match.py, which requires shared significant tokens or line proximity.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from engine.schema import Comment  # noqa: E402
from eval.ground_truth import GroundTruthIssue  # noqa: E402
from eval.match import match_all  # noqa: E402

PROBE = ROOT / "scripts" / "week19_probe_v11.py"
MANIFEST = ROOT / "data" / "iterations" / "week19-probe-manifest-v13.jsonl"
RESULTS = ROOT / "data" / "iterations" / "week19-probe-v11-results.jsonl"


def _to_comment(d: dict) -> Comment:
    return Comment(
        path=d.get("path", ""), line=d.get("line", 0),
        severity=d.get("severity", "nit"), category=d.get("category", "other"),
        title=d.get("title", ""), body=d.get("body", ""),
        confidence=d.get("confidence", 0.0),
    )


def _to_gt(gt: dict) -> GroundTruthIssue:
    return GroundTruthIssue(
        pr=0, id=gt.get("id", ""), title=gt.get("title", ""),
        description=gt.get("description", ""),
        severity=gt.get("severity", "nit"),
        candidate_files=set(gt.get("files", [])),
        line=gt.get("line"),
    )


@pytest.mark.skipif(not RESULTS.exists(), reason="probe results not present")
def test_probe_matcher_agrees_with_eval_match():
    """Every probe row's matched count must equal match_all() on the same data."""
    from week19_probe_v11 import match_comments

    manifest = [json.loads(l) for l in MANIFEST.read_text().strip().split("\n") if l.strip()]
    rows = [json.loads(l) for l in RESULTS.read_text().strip().split("\n") if l.strip()]

    for row in rows:
        entry = next(e for e in manifest if e["repo"] == row["repo"] and e["number"] == row["number"])
        for label, key in [("v9", "v9_comments"), ("v11", "v11_comments")]:
            matched_ids = match_comments(row.get(key, []), entry["gt_issues"])
            comments = [_to_comment(c) for c in row.get(key, [])]
            issues = [_to_gt(gt) for gt in entry["gt_issues"]]
            expected = len(match_all(comments, issues))
            assert len(matched_ids) == expected, (
                f"{row['repo']}#{row['number']} {label}: probe matched "
                f"{len(matched_ids)} but eval/match.py gives {expected}"
            )


def test_loose_rule_inflates_matched_count():
    """The old rule (any comment on any touched file when gt.line is None)
    must match MORE issues than the real matcher, to prove the bug existed."""
    comment = Comment(
        path="src/_pytest/foo.py", line=42, severity="major",
        category="correctness", title="totally unrelated", body="zzz",
        confidence=0.9,
    )
    issue = GroundTruthIssue(
        pr=1, id="rb0", title="## Pull request overview",
        description="some PR description",
        severity="nit",
        candidate_files={"src/_pytest/foo.py", "src/_pytest/bar.py"},
        line=None,
    )
    # Real matcher: no shared tokens, no anchor → no match
    assert match_all([comment], [issue]) == []
    # Old rule: same file, gt.line is None → match (inflation)
    assert comment.path in issue.candidate_files