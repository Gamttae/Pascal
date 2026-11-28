#!/usr/bin/env python3
"""Week 22 cohort: run per_file_multi_agent on the v13 cohort (non-budgeted).

Runs without the budget system to avoid the per-file multi-reservation conflict.
Produces recall/precision metrics against GT.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import sys
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent.parent))

from engine.reviewer import review_pr
from engine.config import Settings
from eval.match import match_all
from eval.ground_truth import GroundTruthIssue
from gt_composition import classify as classify_gt_issue


@dataclass
class CohortResult:
    repo: str
    number: int
    status: str
    error: str | None = None
    comments: list[dict[str, Any]] = field(default_factory=list)
    matched: int = 0
    gt: int = 0
    finding_gt: int = 0
    matched_finding: int = 0
    latency_seconds: float = 0.0


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()]


def save_results(results: list[CohortResult], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        for r in results:
            f.write(json.dumps(r.__dict__) + "\n")


def fetch_pr_cached(repo: str, number: int) -> dict[str, Any]:
    cache_dir = Path(".cache/pr_cache")
    cache_dir.mkdir(parents=True, exist_ok=True)
    # Include context flag in cache key to avoid collision
    include_context = os.environ.get("REVIEW_REPO_CONTEXT", "false").lower() == "true"
    cache_key = f"{repo}#{number}:context={include_context}"
    cache_path = cache_dir / f"{hashlib.sha256(cache_key.encode()).hexdigest()[:16]}.json"
    if cache_path.exists():
        return json.loads(cache_path.read_text())
    from ingest.pull_requests import fetch_pr
    pr = fetch_pr(repo, number, include_context=include_context)
    cache_path.write_text(json.dumps(pr))
    return pr


def finding_class_ids(gt_issues: list[dict[str, Any]]) -> set:
    ids = set()
    for gt in gt_issues:
        text = (gt.get("title") or "") + " " + (gt.get("description") or "")
        if classify_gt_issue(text) == "finding":
            ids.add(gt.get("id"))
    return ids


def match_comments(engine_comments: list[dict[str, Any]], gt_issues: list[dict[str, Any]]) -> set:
    from engine.schema import Comment
    comments = [
        Comment(
            path=c.get("path", ""), line=c.get("line", 0),
            severity=c.get("severity", "nit"), category=c.get("category", "other"),
            title=c.get("title", ""), body=c.get("body", ""),
            confidence=c.get("confidence", 0.0),
        )
        for c in engine_comments
    ]
    issues = [
        GroundTruthIssue(
            pr=0, id=gt.get("id", ""), title=gt.get("title", ""),
            description=gt.get("description", ""),
            severity=gt.get("severity", "nit"),
            candidate_files=set(gt.get("files", [])),
            line=gt.get("line"),
        )
        for gt in gt_issues
    ]
    pairs = match_all(comments, issues)
    return {i.id for _, i in pairs}


def run_cohort(manifest_path: Path, results_path: Path, limit: int, base_delay: float, max_delay: float) -> None:
    manifest = load_jsonl(manifest_path)[:limit]

    existing: dict[tuple[str, int], CohortResult] = {}
    if results_path.exists():
        for data in load_jsonl(results_path):
            existing[(data["repo"], data["number"])] = CohortResult(**data)

    settings = Settings.from_env()
    results: list[CohortResult] = []
    delay = base_delay

    for i, entry in enumerate(manifest):
        repo, number = entry["repo"], entry["number"]
        key = (repo, number)
        if key in existing:
            print(f"[{i+1}/{len(manifest)}] {repo}#{number} (resumed)", flush=True)
            results.append(existing[key])
            continue

        print(f"[{i+1}/{len(manifest)}] {repo}#{number}...", flush=True)
        try:
            pr = fetch_pr_cached(repo, number)
            gt_issues = entry["gt_issues"]
            fc_ids = finding_class_ids(gt_issues)

            start = time.time()
            comments = review_pr(pr, settings=replace(settings, pass_mode="per_file_multi_agent", prompt_version="v11"))
            latency = time.time() - start

            engine_comments = [c.__dict__ for c in comments]
            matched = match_comments(engine_comments, gt_issues)

            result = CohortResult(
                repo=repo, number=number, status="ok",
                comments=engine_comments,
                matched=len(matched), gt=len(gt_issues),
                finding_gt=len(fc_ids), matched_finding=len(matched & fc_ids),
                latency_seconds=latency,
            )
            results.append(result)
            save_results(results, results_path)
            print(f"  ✓ comments={len(engine_comments)} matched={len(matched)}/{len(gt_issues)} "
                  f"finding={len(matched & fc_ids)}/{len(fc_ids)} latency={latency:.1f}s", flush=True)
            delay = base_delay
        except Exception as e:
            error_str = str(e)
            print(f"  ✗ Error: {error_str[:150]}", flush=True)
            results.append(CohortResult(repo=repo, number=number, status="error", error=error_str))
            save_results(results, results_path)
            delay = min(delay * 2, max_delay)

        if i < len(manifest) - 1:
            print(f"  Sleeping {delay:.1f}s...", flush=True)
            time.sleep(delay + random.uniform(0, 1))

    save_results(results, results_path)

    ok = [r for r in results if r.status == "ok"]
    print(f"\nCohort complete: {len(results)} PRs (ok={len(ok)}, error={len(results)-len(ok)})", flush=True)
    cmt = sum(len(r.comments) for r in ok)
    matched = sum(r.matched for r in ok)
    gt = sum(r.gt for r in ok)
    mf = sum(r.matched_finding for r in ok)
    fgt = sum(r.finding_gt for r in ok)
    prec = matched / cmt if cmt else 0.0
    rec = matched / gt if gt else 0.0
    fprec = mf / cmt if cmt else 0.0
    frec = mf / fgt if fgt else 0.0
    print(f"  per_file_multi_agent: comments={cmt} matched={matched}/{gt} precision={prec:.3f} recall={rec:.3f} "
          f"| finding={mf}/{fgt} f-precision={fprec:.3f} f-recall={frec:.3f}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Week 22 cohort: per_file_multi_agent (non-budgeted)")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=200)
    parser.add_argument("--base-delay", type=float, default=3.0)
    parser.add_argument("--max-delay", type=float, default=30.0)
    args = parser.parse_args()
    run_cohort(args.manifest, args.out, args.limit, args.base_delay, args.max_delay)


if __name__ == "__main__":
    main()