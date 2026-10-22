"""Multiplicity-aware matched-row to source-comment identity mapping."""

import pytest

from eval import comment_match


def test_comment_match_pairs_preserves_indices_and_issue_ids():
    comments = [
        {"title": "same", "body": "first", "confidence": 0.9},
        {"title": "same", "body": "unmatched", "confidence": 0.8},
        {"title": "same", "body": "third", "confidence": 0.7},
    ]
    matched = [
        {"comment": comments[0], "issue_id": "g1"},
        {"comment": comments[2], "issue_id": "g3"},
    ]

    pairs = comment_match.comment_match_pairs(comments, matched)

    assert [(index, row["issue_id"]) for index, row in pairs] == [(0, "g1"), (2, "g3")]


def test_comment_match_pairs_preserves_multiplicity_for_identical_outputs():
    duplicate = {"title": "same", "body": "same full object", "confidence": 0.9}
    comments = [duplicate, dict(duplicate)]
    matched = [
        {"comment": duplicate, "issue_id": "g1"},
        {"comment": dict(duplicate), "issue_id": "g2"},
    ]

    pairs = comment_match.comment_match_pairs(comments, matched)

    assert [(index, row["issue_id"]) for index, row in pairs] == [(0, "g1"), (1, "g2")]


def test_comment_match_pairs_rejects_unknown_source_comment():
    with pytest.raises(ValueError, match="does not identify an engine comment"):
        comment_match.comment_match_pairs(
            [{"title": "known"}],
            [{"comment": {"title": "unknown"}, "issue_id": "g1"}],
        )
