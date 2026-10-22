"""Validate scored result rows at every persistence and serving boundary."""
from __future__ import annotations

import json
import re
from collections import Counter
from decimal import Decimal, InvalidOperation

from engine.schema import Comment
from eval.ground_truth import GroundTruthIssue
from eval.match import match_all

_SHA_RE = re.compile(r"^(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_RUN_TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,47}$")
_COMMENT_FIELDS = (
    "path", "line", "severity", "category", "title", "body", "confidence"
)
_COUNT_FIELDS = ("engine_comments", "matched", "nits", "gt_issues", "matched_gt")


def is_benchmark_run_identity(value: object) -> bool:
    base_keys = {"run_tag", "scope_sha256", "repo_context", "ledger_id"}
    accepted_keys = {
        frozenset(base_keys),
        frozenset(base_keys | {"spend_cap_id"}),
        frozenset(base_keys | {"budget_manifest_sha256"}),
        frozenset(base_keys | {"spend_cap_id", "budget_manifest_sha256"}),
    }
    if not isinstance(value, dict) or frozenset(value) not in accepted_keys:
        return False
    return (
        isinstance(value.get("run_tag"), str)
        and bool(_RUN_TAG_RE.fullmatch(value["run_tag"]))
        and isinstance(value.get("scope_sha256"), str)
        and bool(_SHA_RE.fullmatch(value["scope_sha256"]))
        and isinstance(value.get("repo_context"), bool)
        and isinstance(value.get("ledger_id"), str)
        and bool(_SHA_RE.fullmatch(value["ledger_id"]))
        and (
            "spend_cap_id" not in value
            or (
                isinstance(value.get("spend_cap_id"), str)
                and bool(_RUN_TAG_RE.fullmatch(value["spend_cap_id"]))
            )
        )
        and (
            "budget_manifest_sha256" not in value
            or (
                isinstance(value.get("budget_manifest_sha256"), str)
                and bool(_SHA256_RE.fullmatch(value["budget_manifest_sha256"]))
            )
        )
    )


def is_complete_success_record(record: object, *, verify_matcher: bool = False) -> bool:
    """Return whether a status=ok row is complete and internally consistent.

    `verify_matcher=True` also replays the production 1:1 matcher. It requires
    persisted ground-truth line anchors, which newer benchmark rows serialize.
    Legacy score rows can still receive structural validation without claiming
    that their old matcher decisions are reproducible.
    """
    if not isinstance(record, dict) or record.get("status") != "ok":
        return False
    run_bound = "benchmark_run" in record
    if run_bound and not is_benchmark_run_identity(record["benchmark_run"]):
        return False
    verify_matcher = verify_matcher or run_bound
    if (
        not isinstance(record.get("repo"), str)
        or not record["repo"].strip()
        or isinstance(record.get("number"), bool)
        or not isinstance(record.get("number"), int)
        or record["number"] <= 0
        or any(
            not isinstance(record.get(key), str)
            or not _SHA_RE.fullmatch(record[key])
            for key in ("repo_base_sha", "repo_head_sha")
        )
    ):
        return False

    comments = record.get("engine_comments")
    pairs = record.get("matched")
    issues = record.get("gt_issues")
    metrics = record.get("metrics")
    if (
        not isinstance(comments, list)
        or not isinstance(pairs, list)
        or not isinstance(issues, list)
        or not issues
        or not isinstance(metrics, dict)
    ):
        return False

    if any(
        isinstance(metrics.get(key), bool)
        or not isinstance(metrics.get(key), int)
        or metrics[key] < 0
        for key in _COUNT_FIELDS
    ):
        return False
    if (
        metrics["engine_comments"] != len(comments)
        or metrics["matched"] != len(pairs)
        or metrics["gt_issues"] != len(issues)
        or metrics["matched"] > metrics["engine_comments"]
        or metrics["matched_gt"] > metrics["gt_issues"]
        or metrics["nits"] > metrics["engine_comments"]
    ):
        return False

    for comment in comments:
        if (
            not isinstance(comment, dict)
            or any(not isinstance(comment.get(key), str) for key in
                   ("path", "severity", "category", "title", "body"))
            or isinstance(comment.get("line"), bool)
            or not isinstance(comment.get("line"), int)
        ):
            return False
        confidence = comment.get("confidence")
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
            return False
        try:
            parsed_confidence = Decimal(str(confidence))
        except (InvalidOperation, TypeError, ValueError):
            return False
        if not parsed_confidence.is_finite() or not 0 <= parsed_confidence <= 1:
            return False

    issue_ids: list[str] = []
    matched_issue_flags = set()
    for issue in issues:
        if (
            not isinstance(issue, dict)
            or not isinstance(issue.get("id"), str)
            or not issue["id"].strip()
            or issue.get("kind") not in {"body", "line"}
            or any(
                not isinstance(issue.get(key), str)
                for key in ("severity", "title", "description")
            )
            or not isinstance(issue.get("files"), list)
            or any(not isinstance(path, str) for path in issue["files"])
            or not isinstance(issue.get("matched"), bool)
        ):
            return False
        if verify_matcher:
            if "line" not in issue:
                return False
            line = issue["line"]
            if issue["kind"] == "line":
                if isinstance(line, bool) or not isinstance(line, int):
                    return False
            elif line is not None:
                return False
        issue_ids.append(issue["id"])
        if issue["matched"]:
            matched_issue_flags.add(issue["id"])
    if len(set(issue_ids)) != len(issue_ids):
        return False

    engine_comment_counts = Counter()
    try:
        for comment in comments:
            engine_comment_counts[json.dumps(comment, sort_keys=True, allow_nan=False)] += 1
    except (TypeError, ValueError):
        return False

    matched_comment_counts = Counter()
    matched_issue_ids = set()
    for pair in pairs:
        if (
            not isinstance(pair, dict)
            or not isinstance(pair.get("issue_id"), str)
            or pair["issue_id"] not in issue_ids
            or not isinstance(pair.get("comment"), dict)
        ):
            return False
        matched_issue_ids.add(pair["issue_id"])
        try:
            matched_comment_counts[
                json.dumps(pair["comment"], sort_keys=True, allow_nan=False)
            ] += 1
        except (TypeError, ValueError):
            return False

    if (
        len(matched_issue_ids) != len(pairs)
        or matched_issue_ids != matched_issue_flags
        or any(
            count > engine_comment_counts[comment]
            for comment, count in matched_comment_counts.items()
        )
        or metrics["matched_gt"] != len(matched_issue_ids)
        or metrics["nits"] != sum(c["severity"] == "nit" for c in comments)
    ):
        return False

    for key in ("precision", "recall"):
        rate = metrics.get(key)
        if isinstance(rate, bool) or not isinstance(rate, (int, float)):
            return False
        try:
            parsed = Decimal(str(rate))
        except (InvalidOperation, TypeError, ValueError):
            return False
        if not parsed.is_finite() or not 0 <= parsed <= 1:
            return False
    precision = (
        Decimal(metrics["matched"]) / Decimal(metrics["engine_comments"])
        if metrics["engine_comments"]
        else Decimal(0)
    )
    recall = Decimal(metrics["matched_gt"]) / Decimal(metrics["gt_issues"])
    if (
        abs(Decimal(str(metrics["precision"])) - precision) > Decimal("1e-12")
        or abs(Decimal(str(metrics["recall"])) - recall) > Decimal("1e-12")
    ):
        return False

    if verify_matcher:
        try:
            comment_objects = [Comment(**{key: c[key] for key in _COMMENT_FIELDS}) for c in comments]
            issue_objects = [
                GroundTruthIssue(
                    pr=record["number"],
                    id=issue["id"],
                    title=issue["title"],
                    description=issue["description"],
                    severity=issue["severity"],
                    candidate_files=set(issue["files"]),
                    line=issue["line"],
                )
                for issue in issues
            ]
            expected_pairs = [
                {
                    "comment": {
                        key: getattr(comment, key) for key in _COMMENT_FIELDS
                    },
                    "issue_id": issue.id,
                }
                for comment, issue in match_all(comment_objects, issue_objects)
            ]
        except (TypeError, ValueError, KeyError):
            return False
        if pairs != expected_pairs:
            return False
    return True
