"""Precision/recall metrics on the spx-forecaster benchmark.

All inputs are pure data; nothing here calls the network or the model.

"""
from __future__ import annotations

import statistics
from dataclasses import dataclass

from engine.schema import Comment
from eval.ground_truth import GroundTruthIssue
from eval.match import match_all


@dataclass
class PrMetrics:
    pr: int
    engine_comments: int
    matched: int
    nits: int
    gt_issues: int
    matched_gt: int
    gt_critical: int
    matched_critical: int

    @property
    def precision(self) -> float | None:
        return self.matched / self.engine_comments if self.engine_comments else None

    @property
    def recall(self) -> float | None:
        return self.matched_gt / self.gt_issues if self.gt_issues else None


@dataclass
class Aggregate:
    prs: int
    median_comments_per_pr: float
    engine_comments: int
    matched: int
    nits: int
    gt_issues: int
    matched_gt: int
    gt_critical: int
    matched_critical: int

    @property
    def precision(self) -> float:
        return self.matched / self.engine_comments if self.engine_comments else 0.0

    @property
    def recall(self) -> float:
        return self.matched_gt / self.gt_issues if self.gt_issues else 0.0

    @property
    def nit_rate(self) -> float:
        return self.nits / self.engine_comments if self.engine_comments else 0.0


def evaluate(comments_by_pr: dict[int, list[Comment]],
             issues: list[GroundTruthIssue],
             hunk_lines: dict[str, set[int]],
             benchmark_prs: list[int]) -> tuple[list[PrMetrics], Aggregate]:
    per_pr: list[PrMetrics] = []
    for pr in benchmark_prs:
        comments = comments_by_pr.get(pr, [])
        pr_issues = [i for i in issues if i.pr == pr]
        pairs = match_all(comments, pr_issues, hunk_lines)
        matched_gt_ids = {(i.pr, i.id) for _, i in pairs}
        per_pr.append(PrMetrics(
            pr=pr,
            engine_comments=len(comments),
            matched=len(pairs),
            nits=sum(1 for c in comments if c.severity == "nit"),
            gt_issues=len(pr_issues),
            matched_gt=len(matched_gt_ids),
            gt_critical=sum(1 for i in pr_issues if i.severity == "critical"),
            matched_critical=sum(1 for i in pr_issues
                                 if i.severity == "critical" and (i.pr, i.id) in matched_gt_ids),
        ))
    agg = Aggregate(
        prs=len(per_pr),
        median_comments_per_pr=(statistics.median([m.engine_comments for m in per_pr])
                                if per_pr else 0.0),
        engine_comments=sum(m.engine_comments for m in per_pr),
        matched=sum(m.matched for m in per_pr),
        nits=sum(m.nits for m in per_pr),
        gt_issues=sum(m.gt_issues for m in per_pr),
        matched_gt=sum(m.matched_gt for m in per_pr),
        gt_critical=sum(m.gt_critical for m in per_pr),
        matched_critical=sum(m.matched_critical for m in per_pr),
    )
    return per_pr, agg


BAR = {
    "critical_recall": 1.0,     # 4/4 severity-critical findings flagged
    "precision": 0.80,
    "recall": 0.60,
    "median_comments_per_pr": 4.0,
    "nit_rate": 0.10,
}


def bar_report(agg: Aggregate) -> list[tuple[str, str, str, bool]]:
    """(criterion, actual, required, pass) rows for the stop condition."""
    crit = agg.matched_critical / agg.gt_critical if agg.gt_critical else 0.0
    return [
        ("critical recall", f"{agg.matched_critical}/{agg.gt_critical}",
         f"{BAR['critical_recall']:.0%}", crit >= BAR["critical_recall"]),
        ("precision proxy", f"{agg.precision:.2f}", f">= {BAR['precision']:.2f}",
         agg.precision >= BAR["precision"]),
        ("recall", f"{agg.recall:.2f}", f">= {BAR['recall']:.2f}",
         agg.recall >= BAR["recall"]),
        ("median comments/PR", f"{agg.median_comments_per_pr:.1f}",
         f"<= {BAR['median_comments_per_pr']:.1f}",
         agg.median_comments_per_pr <= BAR["median_comments_per_pr"]),
        ("nit rate", f"{agg.nit_rate:.2f}", f"<= {BAR['nit_rate']:.2f}",
         agg.nit_rate <= BAR["nit_rate"]),
    ]
