"""Precision/recall metrics on the spx-forecaster benchmark.

All inputs are pure data; nothing here calls the network or the model.

"""
from __future__ import annotations

import re
import sys
import statistics
from dataclasses import dataclass
from collections import Counter
from pathlib import Path

from engine.schema import Comment
from eval.ground_truth import GroundTruthIssue
from eval.match import match_all

# Re-export the classifier from gt_composition for reuse
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from gt_composition import classify as classify_gt_issue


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
    gt_medium: int
    matched_medium: int
    gt_inline: int
    matched_inline: int
    gt_nit: int
    matched_nit: int
    gt_finding_class: int
    matched_finding_class: int

    @property
    def precision(self) -> float | None:
        return self.matched / self.engine_comments if self.engine_comments else None

    @property
    def recall(self) -> float | None:
        return self.matched_gt / self.gt_issues if self.gt_issues else None

    @property
    def critical_recall(self) -> float | None:
        return self.matched_critical / self.gt_critical if self.gt_critical else None

    @property
    def finding_class_recall(self) -> float | None:
        return self.matched_finding_class / self.gt_finding_class if self.gt_finding_class else None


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
    gt_medium: int
    matched_medium: int
    gt_inline: int
    matched_inline: int
    gt_nit: int
    matched_nit: int
    gt_finding_class: int
    matched_finding_class: int

    @property
    def precision(self) -> float:
        return self.matched / self.engine_comments if self.engine_comments else 0.0

    @property
    def recall(self) -> float:
        return self.matched_gt / self.gt_issues if self.gt_issues else 0.0

    @property
    def critical_recall(self) -> float:
        return self.matched_critical / self.gt_critical if self.gt_critical else 0.0

    @property
    def finding_class_recall(self) -> float:
        return self.matched_finding_class / self.gt_finding_class if self.gt_finding_class else 0.0

    @property
    def nit_rate(self) -> float:
        return self.nits / self.engine_comments if self.engine_comments else 0.0


def evaluate(comments_by_pr: dict[int, list[Comment]],
             issues: list[GroundTruthIssue],
             benchmark_prs: list[int]) -> tuple[list[PrMetrics], Aggregate]:
    per_pr: list[PrMetrics] = []
    for pr in benchmark_prs:
        comments = comments_by_pr.get(pr, [])
        pr_issues = [i for i in issues if i.pr == pr]
        pairs = match_all(comments, pr_issues)
        matched_gt_ids = {(i.pr, i.id) for _, i in pairs}
        
        # Classify finding-class for this PR's GT issues
        pr_finding_class_ids = set()
        for i in pr_issues:
            text = (i.title or "") + " " + (i.description or "")
            if classify_gt_issue(text) == "finding":
                pr_finding_class_ids.add(i.id)
        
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
            gt_medium=sum(1 for i in pr_issues if i.severity == "medium"),
            matched_medium=sum(1 for i in pr_issues
                               if i.severity == "medium" and (i.pr, i.id) in matched_gt_ids),
            gt_inline=sum(1 for i in pr_issues if i.severity == "inline"),
            matched_inline=sum(1 for i in pr_issues
                               if i.severity == "inline" and (i.pr, i.id) in matched_gt_ids),
            gt_nit=sum(1 for i in pr_issues if i.severity == "nit"),
            matched_nit=sum(1 for i in pr_issues
                            if i.severity == "nit" and (i.pr, i.id) in matched_gt_ids),
            gt_finding_class=len(pr_finding_class_ids),
            matched_finding_class=sum(1 for i in pr_issues
                                      if i.id in pr_finding_class_ids and (i.pr, i.id) in matched_gt_ids),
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
        gt_medium=sum(m.gt_medium for m in per_pr),
        matched_medium=sum(m.matched_medium for m in per_pr),
        gt_inline=sum(m.gt_inline for m in per_pr),
        matched_inline=sum(m.matched_inline for m in per_pr),
        gt_nit=sum(m.gt_nit for m in per_pr),
        matched_nit=sum(m.matched_nit for m in per_pr),
        gt_finding_class=sum(m.gt_finding_class for m in per_pr),
        matched_finding_class=sum(m.matched_finding_class for m in per_pr),
    )
    return per_pr, agg


def evaluate_finding_class_only(comments_by_pr: dict[int, list[Comment]],
                                 issues: list[GroundTruthIssue],
                                 benchmark_prs: list[int]) -> tuple[list[PrMetrics], Aggregate]:
    """Evaluate only against finding-class GT issues (using gt_composition classifier)."""
    per_pr: list[PrMetrics] = []
    for pr in benchmark_prs:
        comments = comments_by_pr.get(pr, [])
        pr_issues = [i for i in issues if i.pr == pr]
        
        # Filter to finding-class only
        pr_finding_issues = [
            i for i in pr_issues
            if classify_gt_issue((i.title or "") + " " + (i.description or "")) == "finding"
        ]
        pairs = match_all(comments, pr_finding_issues)
        matched_finding_ids = {(i.pr, i.id) for _, i in pairs}
        
        per_pr.append(PrMetrics(
            pr=pr,
            engine_comments=len(comments),
            matched=len(pairs),
            nits=sum(1 for c in comments if c.severity == "nit"),
            gt_issues=len(pr_finding_issues),
            matched_gt=len(matched_finding_ids),
            gt_critical=0,
            matched_critical=0,
            gt_medium=0,
            matched_medium=0,
            gt_inline=0,
            matched_inline=0,
            gt_nit=0,
            matched_nit=0,
            gt_finding_class=len(pr_finding_issues),
            matched_finding_class=len(matched_finding_ids),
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
        gt_critical=0,
        matched_critical=0,
        gt_medium=0,
        matched_medium=0,
        gt_inline=0,
        matched_inline=0,
        gt_nit=0,
        matched_nit=0,
        gt_finding_class=sum(m.gt_finding_class for m in per_pr),
        matched_finding_class=sum(m.matched_finding_class for m in per_pr),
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
