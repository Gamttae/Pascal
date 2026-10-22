"""Exact, multiplicity-aware association of scored comments and matches."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict, deque


def record_fingerprint(record: dict) -> str:
    """Stable identity for one complete scored PR record."""
    if not isinstance(record, dict):
        raise ValueError("scored PR record must be an object")
    try:
        encoded = json.dumps(
            record, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError("scored PR record is not JSON-serializable") from exc
    return hashlib.sha256(b"adjudication-worklist-v1\0" + encoded).hexdigest()


def _identity(comment: dict) -> str:
    if not isinstance(comment, dict):
        raise ValueError("comment identity must be an object")
    try:
        return json.dumps(
            comment,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
    except (TypeError, ValueError) as exc:
        raise ValueError("comment identity is not JSON-serializable") from exc


def comment_match_pairs(
    engine_comments: list[dict], matched_rows: list[dict]
) -> list[tuple[int, dict]]:
    """Map each stored match row to its exact engine-comment occurrence."""
    if not isinstance(engine_comments, list) or not isinstance(matched_rows, list):
        raise ValueError("engine comments and matched rows must be lists")
    available: dict[str, deque[int]] = defaultdict(deque)
    for index, comment in enumerate(engine_comments):
        available[_identity(comment)].append(index)

    pairs = []
    for row in matched_rows:
        if not isinstance(row, dict) or not isinstance(row.get("comment"), dict):
            raise ValueError("matched row lacks a full comment object")
        identity = _identity(row["comment"])
        indexes = available.get(identity)
        if not indexes:
            raise ValueError("matched row does not identify an engine comment")
        pairs.append((indexes.popleft(), row))
    return sorted(pairs, key=lambda pair: pair[0])


def comment_match_flags(
    engine_comments: list[dict], matched_rows: list[dict]
) -> list[bool]:
    """Return one exact matched flag per engine comment, preserving multiplicity."""
    matched_indices = {
        index for index, _ in comment_match_pairs(engine_comments, matched_rows)
    }
    return [index in matched_indices for index in range(len(engine_comments))]


def unmatched_comments(
    engine_comments: list[dict], matched_rows: list[dict]
) -> list[dict]:
    """Return comments with no exact match, without conflating duplicate titles."""
    flags = comment_match_flags(engine_comments, matched_rows)
    return [
        comment for comment, is_matched in zip(engine_comments, flags) if not is_matched
    ]
