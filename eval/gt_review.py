"""Ground truth from a PR's own human review comments (multi-repo mode).

Public repos carry ground truth directly: line-level review comments
(file+line anchored) and substantive review bodies. The summary-PR mode
(PR #44 enumerating findings) is spx-forecaster-specific and stays in
eval/ground_truth.py; this module handles the general case.

Bot comments (dependabot, coderabbit, greptile, ...) are filtered by the
caller via the `user` field; this module filters approval chatter.
"""
from __future__ import annotations

import re

from eval.ground_truth import GroundTruthIssue

SUB_TAG_RE = re.compile(r"</?sub>")
IMG_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
APPROVAL_RE = re.compile(
    r"^\W*(lgtm|looks good|ship it|approved?|nice|\+1|thank you|thanks|great job)\b",
    re.I,
)
MIN_BODY = 40
# How much body must remain after stripping an approval-ish opening for
# the body to still count as substantive. A review that starts "Nice work,
# but X is broken" is a finding; "Nice!" is not.
MIN_SUBSTANTIVE_AFTER_APPROVAL = 4

# Conversational filler: approval chatter and connectives that carry no
# finding. Deliberately small — errs toward keeping bodies, and a
# false-keep only deflates recall (conservative), while a false-drop
# inflates it.
_APPROVAL_FILLER = {
    "lgtm", "looks", "look", "good", "great", "nice", "ship", "it",
    "approved", "approve", "thanks", "thank", "you", "overall",
    "whenever", "ready", "me", "this", "that", "to", "are", "is", "and",
    "the", "for", "on", "in", "of", "with", "my", "can", "will", "would",
}


def _is_substantive(body: str) -> bool:
    """Whether a review body carries findings, not just approval chatter.

    An approval-prefixed body is dropped only when nothing substantive
    remains after the pleasantry: "Nice catch, but this breaks on Windows"
    is a finding; "LGTM overall, this looks good to me, ship it whenever
    you are ready" is not. Prefix-only matching discarded bodies like
    "Thanks for the cleanup! I think one improvement we can make is to add
    a unit test" whenever they opened with an approval-ish word.
    """
    if len(body) < MIN_BODY:
        return False
    m = APPROVAL_RE.match(body)
    if m is None:
        return True
    remainder = body[m.end():].lower()
    words = [w for w in re.findall(r"[a-z0-9_]+", remainder)
             if len(w) >= 3 and w not in _APPROVAL_FILLER]
    return len(words) >= MIN_SUBSTANTIVE_AFTER_APPROVAL


def clean_body(body: str) -> str:
    """Strip badge/sub markup and images from a review comment body."""
    return IMG_RE.sub("", SUB_TAG_RE.sub("", body)).strip()


def line_comment_issues(pr: dict) -> list[GroundTruthIssue]:
    """Substantive line-level review comments (file+line anchored)."""
    issues = []
    for i, c in enumerate(pr.get("line_comments", [])):
        body = clean_body(c.get("body") or "")
        if not body or len(body) < MIN_BODY:
            continue
        files = {c["path"]} if c.get("path") else set()
        issues.append(GroundTruthIssue(
            pr=pr["number"], id=f"lc{i}",
            title=body[:80], description=body, severity="inline",
            candidate_files=files,
            line=c.get("line") if isinstance(c.get("line"), int) else None,
        ))
    return issues


def review_body_issues(pr: dict) -> list[GroundTruthIssue]:
    """Substantive review bodies (changes-requested / commented).

    A review body discusses the PR as a whole, so candidate_files is the
    full changed-file set — a weak constraint; the shared-token match still
    has to fire for a pair to count.
    """
    files = {f["path"] for f in pr.get("files", [])}
    issues = []
    for i, r in enumerate(pr.get("reviews", [])):
        body = clean_body(r.get("body") or "")
        if not _is_substantive(body):
            continue
        issues.append(GroundTruthIssue(
            pr=pr["number"], id=f"rb{i}",
            title=body[:80], description=body, severity="inline",
            candidate_files=set(files),
        ))
    return issues


def all_issues(pr: dict) -> list[GroundTruthIssue]:
    return line_comment_issues(pr) + review_body_issues(pr)
