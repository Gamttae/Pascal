"""Match engine comments to ground-truth issues.

A comment matches an issue when BOTH hold:
  - the comment's file is one of the issue's candidate files, AND
  - either the two texts share >= MIN_SHARED_TOKENS significant tokens,
    or (for line-anchored issues) the comment's line is within
    LINE_TOLERANCE of the issue's own anchor line.

Significant tokens: lowercased [a-z0-9_]+ of length >= 4, crude singular
strip, minus a small stopword set. Deliberately simple and pinned by
tests; tune only through the tests.

History: an earlier version took a `hunk_lines` map (path -> changed
lines) for the proximity rule. The live benchmark fed it the positions
of the *human review comments* instead of diff hunks, so any engine
comment within 50 lines of any human comment on the same file matched
with zero textual agreement; a later fix fed it real diff hunks, which
are dense and degenerated the rule to "anywhere in a changed file"
(precision inflated to 0.826). Proximity now means what it should have
meant all along: the engine comment sits at the same code region as
that specific human comment's anchor line. Body-level issues carry no
anchor and match on tokens alone.
"""
from __future__ import annotations

import re

from engine.schema import Comment
from eval.ground_truth import GroundTruthIssue

LINE_TOLERANCE = 50
MIN_SHARED_TOKENS = 3
STOPWORDS = {"this", "that", "with", "from", "have", "when", "then", "than",
             "into", "over", "only", "also", "some", "each", "which", "would",
             "could", "should", "there", "their", "will", "been", "were",
             "after", "before", "about", "does", "done"}


def significant_tokens(text: str) -> set[str]:
    out = set()
    for tok in re.findall(r"[a-z0-9_]+", text.lower()):
        if len(tok) >= 4 and tok not in STOPWORDS:
            out.add(tok[:-1] if tok.endswith("s") and len(tok) > 4 else tok)
    return out


def shared_tokens(a: str, b: str) -> set[str]:
    return significant_tokens(a) & significant_tokens(b)


def comment_matches_issue(comment: Comment, issue: GroundTruthIssue) -> bool:
    if comment.path not in issue.candidate_files:
        return False
    if len(shared_tokens(comment.title + " " + comment.body,
                         issue.title + " " + issue.description)) >= MIN_SHARED_TOKENS:
        return True
    if issue.line is None:
        return False
    return abs(comment.line - issue.line) <= LINE_TOLERANCE


def match_all(comments: list[Comment],
              issues: list[GroundTruthIssue]) -> list[tuple[Comment, GroundTruthIssue]]:
    """Greedy 1:1 matching, most confident comments first."""
    pairs: list[tuple[Comment, GroundTruthIssue]] = []
    taken: set[int] = set()
    for c in sorted(comments, key=lambda c: -c.confidence):
        for i, issue in enumerate(issues):
            if i in taken:
                continue
            if comment_matches_issue(c, issue):
                pairs.append((c, issue))
                taken.add(i)
                break
    return pairs
