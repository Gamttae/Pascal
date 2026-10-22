"""Generated review summaries must preserve exact match identities."""

import importlib.util
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "gen_reviews", REPO / "scripts" / "gen_reviews.py"
)
assert _spec is not None and _spec.loader is not None
gen_reviews = importlib.util.module_from_spec(_spec)
sys.modules["gen_reviews"] = gen_reviews
_spec.loader.exec_module(gen_reviews)


def test_render_distinguishes_duplicate_title_comments():
    matched = {
        "path": "a.py",
        "line": 1,
        "severity": "major",
        "category": "correctness",
        "title": "same title",
        "body": "matched body",
        "confidence": 0.9,
    }
    unmatched = {**matched, "line": 2, "body": "unmatched body", "confidence": 0.8}
    record = {
        "repo": "o/r",
        "number": 1,
        "title": "PR",
        "status": "ok",
        "model": "model",
        "reasoning": "medium",
        "min_confidence": 0.7,
        "metrics": {
            "engine_comments": 2,
            "matched": 1,
            "gt_issues": 0,
            "matched_gt": 0,
        },
        "engine_comments": [matched, unmatched],
        "matched": [{"comment": matched, "issue_id": "g1"}],
        "gt_issues": [],
    }

    output = gen_reviews.render(record, "fixture.jsonl")

    assert output.count("✅ matched human") == 1
    assert output.count("· unmatched") == 1


def test_render_handles_sparse_error_record():
    record = {
        "repo": "o/r",
        "number": 2,
        "status": "error",
        "error": "RuntimeError: fetch failed",
    }

    output = gen_reviews.render(record, "fixture.jsonl")

    assert "Status: error" in output
    assert "_The engine posted no comments on this PR._" in output
