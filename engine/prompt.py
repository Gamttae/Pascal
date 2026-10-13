"""Prompt construction. PROMPT_VERSION is part of the LLM cache key, so
bumping it deliberately invalidates cached responses when the prompt changes.

"""
from __future__ import annotations

PROMPT_VERSION = "v3"  # v3: tighter total-diff budget (1500 lines ≈ 10k tokens)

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
MAX_TOTAL_LINES = 1500  # ~10k tokens of diff; 30k-token prompts took 4min+ at reasoning=low
MIN_FILE_LINES = 15     # every changed file keeps at least this much review surface


def _truncate(patch: str, max_lines: int = MAX_PATCH_LINES) -> str:
    lines = patch.splitlines()
    if len(lines) <= max_lines:
        return patch
    head = lines[:max_lines]
    return "\n".join(head) + f"\n... [truncated {len(lines) - max_lines} more lines]"


def _compute_caps(files: list[dict]) -> list[int]:
    """Per-file line caps so the whole diff fits MAX_TOTAL_LINES.

    Under budget: every file gets the full per-file cap. Over budget: each
    file gets a proportional share of the budget (floored at MIN_FILE_LINES)
    so no changed file is dropped entirely.
    """
    counts = [len(f["patch"].splitlines()) for f in files]
    total = sum(counts)
    if total <= MAX_TOTAL_LINES:
        return [MAX_PATCH_LINES] * len(files)
    return [max(MIN_FILE_LINES, int(MAX_TOTAL_LINES * n / total)) for n in counts]


def build_messages(title: str, body: str, files: list[dict]) -> list[dict]:
    """files: [{"path": ..., "patch": ...}] as stored by the ingest step."""
    parts = [f"# PR: {title}"]
    if body:
        parts.append(f"## PR description\n{body}")
    parts.append("## Changed files (unified diffs)")
    with_patch = [f for f in files if f.get("patch")]
    for f, cap in zip(with_patch, _compute_caps(with_patch)):
        parts.append(f"### {f['path']}\n```diff\n{_truncate(f['patch'], cap)}\n```")
    return [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": "\n\n".join(parts)},
    ]
