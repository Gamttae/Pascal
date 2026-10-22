"""review_pr: prompt -> model -> tolerant parse -> gate -> sorted comments."""
from __future__ import annotations

import json
import math

from .client import chat
from .config import Settings
from .gate import apply_gate, filter_added_line_comments
from .prompt import PROMPT_VERSION, build_messages
from .schema import Comment

VALID_SEVERITIES = ("blocker", "major", "minor", "nit")


def parse_findings(text: str) -> list[dict]:
    """Tolerantly extract the JSON array from model output."""
    start, end = text.find("["), text.rfind("]")
    if start == -1 or end <= start:
        return []
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return []
    return [d for d in data if isinstance(d, dict)]


def to_comment(d: dict) -> Comment | None:
    """Map one raw model dict to a Comment, clamping junk values."""
    path = d.get("path")
    if not isinstance(path, str) or not path:
        return None
    raw_line = d.get("line")
    if isinstance(raw_line, bool):
        return None
    raw_confidence = d.get("confidence")
    if isinstance(raw_confidence, bool):
        return None
    try:
        line = int(raw_line or 0)
        confidence = float(raw_confidence or 0.0)
    except (TypeError, ValueError, OverflowError):
        return None
    if isinstance(raw_line, float) and raw_line != line:
        return None
    if not math.isfinite(confidence):
        return None
    severity = d.get("severity") if d.get("severity") in VALID_SEVERITIES else "minor"
    return Comment(
        path=path,
        line=max(line, 0),
        severity=severity,
        category=str(d.get("category") or "correctness"),
        title=str(d.get("title") or "untitled").strip(),
        body=str(d.get("body") or "").strip(),
        confidence=min(max(confidence, 0.0), 1.0),
    )


def review_pr(pr: dict, settings: Settings, *, budget=None) -> list[Comment]:
    """pr: one record from data/prs.jsonl (title, body, files)."""
    messages = build_messages(pr.get("title", ""), pr.get("body") or "", pr.get("files", []))
    kwargs = {"budget": budget} if budget is not None else {}
    text = chat(messages, settings, PROMPT_VERSION, **kwargs)
    comments = [c for c in (to_comment(d) for d in parse_findings(text)) if c is not None]
    comments, _ = filter_added_line_comments(comments, pr.get("files") or [])
    return sorted(
        apply_gate(comments, settings.min_confidence, settings.allow_nits),
        key=lambda c: c.sort_key(),
    )
