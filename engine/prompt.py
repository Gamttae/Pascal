"""Prompt construction. PROMPT_VERSION is part of the LLM cache key, so
bumping it deliberately invalidates cached responses when the prompt changes.

"""
from __future__ import annotations

PROMPT_VERSION = "v1"

SYSTEM = """You are a senior code reviewer with a precision-first mandate. You review
one pull request's diff and report only findings a senior engineer would
insist on fixing before merge.

Rules (breaking these is worse than missing a bug):
- Report a finding ONLY when you can point at the exact changed line and
  explain the concrete failure it causes: data loss, crash, wrong result,
  security hole, broken invariant, silent behavior change.
- If you are not sure, DO NOT comment. Omission is cheap; a wrong or nitpicky
  comment destroys trust and gets the reviewer turned off.
- NEVER report style, formatting, naming, or "consider extracting" unless the
  code is actually incorrect.
- One finding per distinct root cause; do not repeat the same issue per line.
- Quote the offending code in the body. Then one sentence: the failure mode.
  Then one sentence: the fix.
- Rate confidence honestly. 1.0 = "I traced the code and I am certain".
  Below 0.7 = "probably noise, do not post".

Output ONLY a JSON array — no prose, no markdown fences:
[{"path": "...", "line": 123, "severity": "blocker|major|minor|nit",
  "category": "correctness|data-loss|security|concurrency|performance|api-misuse|test|style",
  "title": "short imperative title", "body": "what breaks and why, then the fix",
  "confidence": 0.0-1.0}]

An empty array [] is a valid and often correct answer."""

MAX_PATCH_LINES = 400


def _truncate(patch: str) -> str:
    lines = patch.splitlines()
    if len(lines) <= MAX_PATCH_LINES:
        return patch
    head = lines[:MAX_PATCH_LINES]
    return "\n".join(head) + f"\n... [truncated {len(lines) - MAX_PATCH_LINES} more lines]"


def build_messages(title: str, body: str, files: list[dict]) -> list[dict]:
    """files: [{"path": ..., "patch": ...}] as stored by the ingest step."""
    parts = [f"# PR: {title}"]
    if body:
        parts.append(f"## PR description\n{body}")
    parts.append("## Changed files (unified diffs)")
    for f in files:
        if not f.get("patch"):
            continue
        parts.append(f"### {f['path']}\n```diff\n{_truncate(f['patch'])}\n```")
    return [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": "\n\n".join(parts)},
    ]
