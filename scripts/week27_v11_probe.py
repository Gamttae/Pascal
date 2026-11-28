#!/usr/bin/env python3
"""v11-only probe: fast, cached single-pass review.

Usage: python scripts/week27_v11_probe.py --manifest data/iterations/week19-probe-manifest-v13.jsonl --out data/iterations/week27-v11-live-25pr.jsonl --limit 25
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent))

from engine.reviewer import review_pr
from engine.config import Settings
from engine.budget import SpendLedger

class ProbeLedger(SpendLedger):
    def __init__(self):
        pass
    def reserve_attempt(self, job_id, attempt_id, amount_usd, *, request_fingerprint=None):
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


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(l) for l in path.read_text().strip().split("\n") if l.strip()]


def save_results(results: list[Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        for r in results:
            f.write(json.dumps(r.__dict__) + "\n")


@dataclass
class ProbeResult:
    repo: str
    number: int
    status: str
    error: str | None = None
    v11_comments: list[dict[str, Any]] = field(default_factory=list)
    v11_matched: int = 0
    gt: int = 0
    finding_gt: int = 0
    v11_matched_finding: int = 0
    latency_v11: float = 0.0


def fetch_pr_cached(repo: str, number: int) -> dict[str, Any]:
    import hashlib
    cache_dir = Path(".cache/pr_cache")
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_key = f"{repo}#{number}:context=false"
    cache_path = cache_dir / f"{hashlib.sha256(cache_key.encode()).hexdigest()[:16]}.json"
    if cache_path.exists():
        return json.loads(cache_path.read_text())
    from ingest.pull_requests import fetch_pr
    pr = fetch_pr(repo, number, include_context=False)
    cache_path.write_text(json.dumps(pr))
    return pr


def finding_class_ids(gt_issues: list[dict[str, Any]]) -> set:
    from scripts.gt_composition import classify
    ids = set()
    for gt in gt_issues:
        text = (gt.get("title") or "") + " " + (gt.get("description") or "")
        if classify(text) == "finding":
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
            candidate_files=set(gt.get("files", [])), line=gt.get("line"),
        )
        for gt in gt_issues
    ]
    pairs = match_all(comments, issues)
    return {i.id for _, i in pairs}


def run_v11(pr: dict, settings: Settings, prompt_version: str = "v11", budget=None) -> tuple[list[dict], float]:
    from dataclasses import replace
    start = time.time()
    s = replace(settings, prompt_version=prompt_version, pass_mode="single")
    comments = review_pr(pr, settings=s, budget=budget)
    return [c.__dict__ for c in comments], time.time() - start


def run_probe(manifest_path: Path, results_path: Path, limit: int,
              base_delay: float, max_delay: float, prompt_version: str = "v11") -> None:
    manifest = load_jsonl(manifest_path)[:limit]

    existing: dict[tuple[str, int], ProbeResult] = {}
    if results_path.exists():
        for data in load_jsonl(results_path):
            existing[(data["repo"], data["number"])] = ProbeResult(**data)

    ledger = ProbeLedger()
    budget = None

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
            gt_issues = entry.get("gt_issues", [])
            fc_ids = finding_class_ids(gt_issues)

            v11_comments, lat_v11 = run_v11(pr, settings, prompt_version=prompt_version, budget=budget)

            v11_matched = match_comments(v11_comments, gt_issues)

            result = ProbeResult(
                repo=repo, number=number, status="ok",
                v11_comments=v11_comments,
                v11_matched=len(v11_matched),
                gt=len(gt_issues), finding_gt=len(fc_ids),
                v11_matched_finding=len(v11_matched & fc_ids),
                latency_v11=lat_v11,
            )
            results.append(result)
            save_results(results, results_path)
            print(f"  ✓ v11={len(v11_comments)}cmt/{len(v11_matched)}m/{lat_v11:.0f}s gt={len(gt_issues)} (finding={len(fc_ids)})", flush=True)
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
    total_matched = sum(r.v11_matched for r in ok)
    total_gt = sum(r.gt for r in ok)
    total_finding = sum(r.finding_gt for r in ok)
    total_fmatched = sum(r.v11_matched_finding for r in ok)
    if ok:
        print(f"  v11: comments={sum(len(r.v11_comments) for r in ok)} matched={total_matched}/{total_gt} recall={total_matched/total_gt if total_gt else 0:.3f} | finding={total_fmatched}/{total_finding} frecall={total_fmatched/total_finding if total_finding else 0:.3f}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="v11-only probe: single-pass, cached, fast")
    ap.add_argument("--manifest", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--limit", type=int, default=25)
    ap.add_argument("--base-delay", type=float, default=3.0)
    ap.add_argument("--max-delay", type=float, default=30.0)
    ap.add_argument("--prompt", default="v11", help="prompt version: v11 (baseline) or v14 (breadth)")
    args = ap.parse_args()
    run_probe(args.manifest, args.out, args.limit, args.base_delay, args.max_delay, args.prompt)