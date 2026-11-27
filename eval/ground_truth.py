"""Turn a post-merge review summary PR (e.g. #44) into ground-truth issues.

The summary body enumerates findings as bold bullets:

    **PR#40 D1 — non-streaming fallback report discarded after a stalled stream.**
    `_stream_hollow` declared any run with events non-empty hollow, ...

Each bullet becomes one GroundTruthIssue. Because the body does not name file
paths reliably, candidate files are derived structurally: files changed by the
summary PR that were ALSO changed by the originating PR (a fix for a bug
introduced in PR N must touch a file PR N touched).

Inline review comments left on the originating PRs themselves are added as
ground-truth issues too.

"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

OPENER_RE = re.compile(r"\*\*PR#(\d+)\s+([A-Z]\d+(?:/[A-Z]\d+)*)")
HEADING_RE = re.compile(r"^##\s+(.+)$", re.M)
HUNK_RE = re.compile(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


@dataclass
class GroundTruthIssue:
    pr: int
    id: str            # e.g. "D1" or "D2/D3"
    title: str
    description: str
    severity: str      # "critical" | "medium" | "inline"
    candidate_files: set[str] = field(default_factory=set)
    line: int | None = None  # anchor line for line-anchored issues; None
                             # for whole-PR body issues (token match only)


def _clean_title(raw: str) -> str:
    t = raw.strip().lstrip("*").strip().lstrip("—–-").strip()
    return t.rstrip("*").strip()


def parse_summary_body(body: str) -> list[GroundTruthIssue]:
    """Parse the review-summary PR body into issues (severity from section)."""
    issues: list[GroundTruthIssue] = []
    headings = [(m.start(), m.group(1)) for m in HEADING_RE.finditer(body)]
    matches = list(OPENER_RE.finditer(body))
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(body)
        bullet = body[m.end():end]
        first, _, rest = bullet.partition("**")
        section = next((h for pos, h in reversed(headings) if pos < m.start()), "")
        severity = "critical" if "critical" in section.lower() else "medium"
        issues.append(GroundTruthIssue(
            pr=int(m.group(1)), id=m.group(2),
            title=_clean_title(first), description=rest.strip(),
            severity=severity))
    return issues


def summary_diff_hunks(diff_text: str) -> dict[str, set[int]]:
    """New-side changed line numbers per file, from a unified diff."""
    hunks: dict[str, set[int]] = {}
    path = None
    for line in diff_text.splitlines():
        if line.startswith("diff --git"):
            m = re.search(r" b/(.+)$", line)
            path = m.group(1) if m else None
        elif line.startswith("@@") and path:
            m = HUNK_RE.match(line)
            if m:
                start = int(m.group(1))
                count = int(m.group(2) or 1)
                hunks.setdefault(path, set()).update(range(start, start + count))
    return hunks


def attach_candidate_files(issues: list[GroundTruthIssue],
                           summary_diff: str,
                           prs_by_number: dict[int, dict]) -> None:
    """candidate_files = (files changed by summary PR) ∩ (files changed by
    the originating PR), in place."""
    changed_by_summary = set(summary_diff_hunks(summary_diff))
    for issue in issues:
        origin = prs_by_number.get(issue.pr, {})
        changed_by_pr = {f["path"] for f in origin.get("files", [])}
        issue.candidate_files = changed_by_summary & changed_by_pr


def inline_comment_issues(prs_by_number: dict[int, dict], summary_diff: str) -> list[GroundTruthIssue]:
    """Inline review comments on the originating PRs are ground truth too."""
    issues = []
    for number, pr in prs_by_number.items():
        for c in pr.get("line_comments", []):
            if c.get("path") and len(c.get("body", "")) >= 20:
                issues.append(GroundTruthIssue(
                    pr=number, id="inline", title=c["body"][:80],
                    description=c["body"], severity="inline",
                    candidate_files={c["path"]},
                    line=c.get("line") if isinstance(c.get("line"), int) else None))
    attach_candidate_files(issues, summary_diff, prs_by_number)
    return issues
