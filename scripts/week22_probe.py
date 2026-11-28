#!/usr/bin/env python3
"""Week 22 probe: v11 vs per_file_multi_agent vs ensemble_per_file_multi_agent.

Reuses the week19 manifest (GT extracted from the v13 cohort) and the
same match rule. Only runs the three modes we're comparing; results
append-resume so reruns skip completed PRs.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
import time
import traceback
from decimal import Decimal
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent))

from engine.reviewer import review_pr
from engine.config import Settings
from engine.budget import ReviewBudget, SpendLedger


class ProbeLedger:
    """Minimal SpendLedger implementation for probes (no real billing)."""

    def __init__(self):
        self.reservations = {}

    def reserve_attempt(self, job_id, attempt_id, amount_usd, *, request_fingerprint=None):
        self.reservations[(job_id, attempt_id)] = {"amount": amount_usd}
        return True

    def request_response(self, job_id, request_fingerprint):
        return None

    def settle_attempt(self, job_id, attempt_id, actual_usd, *, details):
        return True

    def record_attempt_response(self, job_id, attempt_id, details):
        return True

    def release_attempt(self, job_id, attempt_id, *, proof):
        return True

    def spend_attempts(self, job_id):
        return []
from gt_composition import classify as classify_gt_issue


@dataclass
class ProbeResult:
    repo: str
    number: int
    status: str
    error: str | None = None
    v11_comments: list[dict[str, Any]] = field(default_factory=list)
    pfma_comments: list[dict[str, Any]] = field(default_factory=list)
    epfma_comments: list[dict[str, Any]] = field(default_factory=list)
    v11_matched: int = 0
    pfma_matched: int = 0
    epfma_matched: int = 0
    gt: int = 0
    finding_gt: int = 0
    v11_matched_finding: int = 0
    pfma_matched_finding: int = 0
    epfma_matched_finding: int = 0
    latency_v11: float = 0.0
    latency_pfma: float = 0.0
    latency_epfma: float = 0.0


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(l) for l in path.read_text().strip().split("\n") if l.strip()]


def save_results(results: list[ProbeResult], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        for r in results:
            f.write(json.dumps(r.__dict__) + "\n")


def fetch_pr_cached(repo: str, number: int) -> dict[str, Any]:
    import hashlib
    import os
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
    from eval.ground_truth import GroundTruthIssue
    from eval.match import match_all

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


def run_mode(pr: dict, settings: Settings, pass_mode: str | None, prompt_version: str = "v11", budget=None) -> tuple[list[dict], float]:
    start = time.time()
    s = replace(settings, pass_mode=pass_mode, prompt_version=prompt_version) if pass_mode else replace(settings, prompt_version=prompt_version)
    comments = review_pr(pr, settings=s, budget=budget)
    return [c.__dict__ for c in comments], time.time() - start


def run_probe(manifest_path: Path, results_path: Path, limit: int, base_delay: float, max_delay: float) -> None:
    manifest = load_jsonl(manifest_path)[:limit]

    existing: dict[tuple[str, int], ProbeResult] = {}
    if results_path.exists():
        for data in load_jsonl(results_path):
            existing[(data["repo"], data["number"])] = ProbeResult(**data)

    ledger = ProbeLedger()
    budget = ReviewBudget(
        ledger=ledger,
        job_id=f"probe-{os.getpid()}-{time.time()}",
        max_completion_tokens=200000,
        max_rpc_cost_usd=None,  # no cap for probing
    )

    settings = Settings.from_env()
    results: list[ProbeResult] = []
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

            v11_comments, lat_v11 = run_mode(pr, settings, None, budget=None)
            pfma_comments, lat_pfma = run_mode(pr, settings, "per_file_multi_agent", budget=budget.for_batch(1))
            epfma_comments, lat_epfma = run_mode(pr, settings, "ensemble_per_file_multi_agent", budget=budget.for_batch(1))

            v11_matched = match_comments(v11_comments, gt_issues)
            pfma_matched = match_comments(pfma_comments, gt_issues)
            epfma_matched = match_comments(epfma_comments, gt_issues)

            result = ProbeResult(
                repo=repo, number=number, status="ok",
                v11_comments=v11_comments, pfma_comments=pfma_comments,
                epfma_comments=epfma_comments,
                v11_matched=len(v11_matched), pfma_matched=len(pfma_matched),
                epfma_matched=len(epfma_matched),
                gt=len(gt_issues), finding_gt=len(fc_ids),
                v11_matched_finding=len(v11_matched & fc_ids),
                pfma_matched_finding=len(pfma_matched & fc_ids),
                epfma_matched_finding=len(epfma_matched & fc_ids),
                latency_v11=lat_v11, latency_pfma=lat_pfma, latency_epfma=lat_epfma,
            )
            results.append(result)
            save_results(results, results_path)
            print(f"  ✓ v11={len(v11_comments)}cmt/{len(v11_matched)}m/{lat_v11:.0f}s "
                  f"pfma={len(pfma_comments)}cmt/{len(pfma_matched)}m/{lat_pfma:.0f}s "
                  f"epfma={len(epfma_comments)}cmt/{len(epfma_matched)}m/{lat_epfma:.0f}s "
                  f"gt={len(gt_issues)} (finding={len(fc_ids)})", flush=True)
            delay = base_delay
        except Exception as e:
            traceback.print_exc()
            error_str = str(e)
            print(f"  ✗ Error: {error_str[:150]}", flush=True)
            results.append(ProbeResult(repo=repo, number=number, status="error", error=error_str))
            save_results(results, results_path)
            delay = min(delay * 2, max_delay)

        if i < len(manifest) - 1:
            print(f"  Sleeping {delay:.1f}s...", flush=True)
            time.sleep(delay + random.uniform(0, 1))

    save_results(results, results_path)

    ok = [r for r in results if r.status == "ok"]
    print(f"\nProbe complete: {len(results)} PRs (ok={len(ok)}, error={len(results)-len(ok)})", flush=True)
    for label, cmt_key, matched_key, lat_key in [
        ("v11", "v11_comments", "v11_matched", "latency_v11"),
        ("per_file_multi_agent", "pfma_comments", "pfma_matched", "latency_pfma"),
        ("ensemble_per_file_multi_agent", "epfma_comments", "epfma_matched", "latency_epfma"),
    ]:
        cmt = sum(len(getattr(r, cmt_key, [])) for r in ok)
        matched = sum(getattr(r, matched_key, 0) for r in ok)
        mf = sum(getattr(r, matched_key + "_finding", 0) for r in ok)
        gt = sum(r.gt for r in ok)
        fgt = sum(r.finding_gt for r in ok)
        lat = [getattr(r, lat_key, 0.0) for r in ok]
        prec = matched / cmt if cmt else 0.0
        rec = matched / gt if gt else 0.0
        fprec = mf / cmt if cmt else 0.0
        frec = mf / fgt if fgt else 0.0
        print(f"  {label}: comments={cmt} matched={matched}/{gt} precision={prec:.3f} recall={rec:.3f} "
              f"| finding={mf}/{fgt} f-precision={fprec:.3f} f-recall={frec:.3f} "
              f"| latency mean={sum(lat)/len(lat):.0f}s max={max(lat):.0f}s" if lat else "", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Week 22 probe: v11 vs per-file multi-agent vs ensemble")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--base-delay", type=float, default=3.0)
    parser.add_argument("--max-delay", type=float, default=30.0)
    args = parser.parse_args()
    run_probe(args.manifest, args.out, args.limit, args.base_delay, args.max_delay)


if __name__ == "__main__":
    main()
