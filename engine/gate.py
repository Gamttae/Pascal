"""The precision gate — the only thing between raw model output and what a
human reviewer would tolerate. It applies conservative confidence, nit,
duplicate, and changed-line anchor rules:

1. Confidence floor: the model must believe its own finding.
2. Nit suppression: style/formatting noise is dropped unless the model is
   very sure, and only when nits are enabled at all.
3. Added-line anchoring: findings must refer to an added line in a changed
   repository-relative path. Apply this before deduplication so an unpostable
   candidate cannot suppress a postable finding nearby.
4. Duplicate suppression: same-location or identical-title findings collapse
   to the most confident candidate.

Everything downstream (eval, reports) sees only gated comments.

"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import PurePosixPath

from .schema import Comment

NIT_CATEGORIES = {"style"}
_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def changed_right_lines(patch: str | None) -> set[int]:
    """Return new-side added lines from a unified diff patch."""
    if not isinstance(patch, str) or not patch:
        return set()
    added: set[int] = set()
    right_line: int | None = None
    for line in patch.splitlines():
        if line.startswith("@@"):
            match = _HUNK.match(line)
            right_line = int(match.group(1)) if match else None
            continue
        if right_line is None or line.startswith("\\"):
            continue
        if line.startswith("+"):
            added.add(right_line)
            right_line += 1
        elif line.startswith("-"):
            continue
        elif line.startswith(" "):
            right_line += 1
    return added


def filter_added_line_comments(
    comments: Iterable[Comment],
    files: Iterable[dict],
) -> tuple[list[Comment], list[dict[str, str]]]:
    """Keep comments on added lines in changed, repository-relative paths."""
    added_by_path = {}
    for file in files:
        if not isinstance(file, dict):
            continue
        path = file.get("filename") or file.get("path")
        if isinstance(path, str) and path:
            added_by_path[path] = changed_right_lines(file.get("patch"))

    valid = []
    rejected = []
    for comment in comments:
        path = comment.path
        if not isinstance(path, str) or not path:
            reason = "invalid_path"
        else:
            pure_path = PurePosixPath(path)
            if pure_path.is_absolute() or ".." in pure_path.parts:
                reason = "invalid_path"
            elif path not in added_by_path:
                reason = "file_not_changed"
            elif comment.line not in added_by_path[path]:
                reason = "line_not_added"
            else:
                valid.append(comment)
                continue
        rejected.append({"title": comment.title, "reason": reason})
    return valid, rejected


def passes_gate(comment: Comment, min_confidence: float, allow_nits: bool) -> bool:
    if comment.confidence < min_confidence:
        return False
    if comment.severity == "nit":
        return allow_nits and comment.confidence >= 0.9
    if comment.category in NIT_CATEGORIES and comment.confidence < 0.9:
        return False
    return True


def dedupe(comments: Iterable[Comment]) -> list[Comment]:
    """Same file + line within ±3, or identical title: keep the most confident."""
    kept: list[Comment] = []
    for c in sorted(comments, key=lambda c: -c.confidence):
        clash = any(
            o.path == c.path and abs(o.line - c.line) <= 3 for o in kept
        ) or any(o.title.strip().lower() == c.title.strip().lower() for o in kept)
        if not clash:
            kept.append(c)
    return kept


def apply_gate(comments: Iterable[Comment], min_confidence: float, allow_nits: bool) -> list[Comment]:
    return dedupe([c for c in comments if passes_gate(c, min_confidence, allow_nits)])
