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
        if not body or len(body) < MIN_BODY or APPROVAL_RE.match(body):
            continue
        issues.append(GroundTruthIssue(
            pr=pr["number"], id=f"rb{i}",
            title=body[:80], description=body, severity="inline",
            candidate_files=set(files),
        ))
    return issues


def all_issues(pr: dict) -> list[GroundTruthIssue]:
    return line_comment_issues(pr) + review_body_issues(pr)
