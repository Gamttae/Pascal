"""The precision gate — the only thing between raw model output and what a
human reviewer would tolerate. Two conservative rules:

1. Confidence floor: the model must believe its own finding.
2. Nit suppression: style/formatting noise is dropped unless the model is
   very sure, and only when nits are enabled at all.

Everything downstream (eval, reports) sees only gated comments.

"""
from __future__ import annotations

from collections.abc import Iterable

from .schema import Comment

NIT_CATEGORIES = {"style"}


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
