#!/usr/bin/env python3
"""Week 16 per-file probe: compare per-file vs single-pass on 25-PR sample.

Rate-limited, resumable, with explicit backoff.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent.parent))

from engine.reviewer import review_pr, review_pr_per_file
from engine.config import Settings
from engine.schema import Comment
from ingest.pull_requests import fetch_pr


@dataclass
class PRRecord:
    repo: str
    number: int
    title: str
    head_sha: str
    base_sha: str


@dataclass
class ProbeResult:
    repo: str
    number: int
    status: str
    error: str | None = None
    single_pass_comments: list[dict[str, Any]] = field(default_factory=list)
    per_file_comments: list[dict[str, Any]] = field(default_factory=list)
    checklist_comments: list[dict[str, Any]] = field(default_factory=list)
    multi_pass_comments: list[dict[str, Any]] = field(default_factory=list)
    single_pass_matched: int = 0
    per_file_matched: int = 0
    checklist_matched: int = 0
    multi_pass_matched: int = 0
    single_pass_gt: int = 0
    per_file_gt: int = 0
    checklist_gt: int = 0
    multi_pass_gt: int = 0
    files: int = 0
    latency_seconds: float = 0.0


def load_manifest(path: Path) -> list[dict[str, Any]]:
    """Load manifest JSONL."""
    manifest = []
    for line in path.read_text().strip().split("\n"):
        if line.strip():
            manifest.append(json.loads(line))
    return manifest


def save_results(results: list[ProbeResult], path: Path) -> None:
    """Save results as JSONL."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        for r in results:
            f.write(json.dumps(
                {
                    "repo": r.repo,
                    "number": r.number,
                    "status": r.status,
                    "error": r.error,
                    "single_pass_comments": r.single_pass_comments,
                    "per_file_comments": r.per_file_comments,
                    "checklist_comments": r.checklist_comments,
                    "multi_pass_comments": r.multi_pass_comments,
                    "single_pass_matched": r.single_pass_matched,
                    "per_file_matched": r.per_file_matched,
                    "checklist_matched": r.checklist_matched,
                    "multi_pass_matched": r.multi_pass_matched,
                    "single_pass_gt": r.single_pass_gt,
                    "per_file_gt": r.per_file_gt,
                    "checklist_gt": r.checklist_gt,
                    "multi_pass_gt": r.multi_pass_gt,
                    "files": r.files,
                    "latency_seconds": r.latency_seconds,
                }
            ) + "\n")


def fetch_pr_cached(repo: str, number: int) -> dict[str, Any]:
    """Fetch PR with caching."""
    cache_dir = Path(".cache/pr_cache")
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_key = f"{repo}#{number}"
    cache_path = cache_dir / f"{hashlib.sha256(cache_key.encode()).hexdigest()[:16]}.json"
    
    if cache_path.exists():
        return json.loads(cache_path.read_text())
    
    pr = fetch_pr(repo, number)
    cache_path.write_text(json.dumps(pr))
    return pr


def review_single_pass(pr: dict, settings: Settings) -> list[dict[str, Any]]:
    """Run single-pass review and serialize comments to plain dicts."""
    try:
        comments: list[Comment] = review_pr(pr, settings=settings)
        # Serialize to JSON‑friendly dicts
        return [c.__dict__ for c in comments]
    except Exception as e:
        print(f"  Single-pass error: {e}")
        return []


def review_per_file(pr: dict[str, Any], settings: Settings) -> list[dict[str, Any]]:
    """Run per‑file review via the engine's dispatch path."""
    from dataclasses import replace
    pf_settings = replace(settings, pass_mode="per_file")
    try:
        comments: list[Comment] = review_pr(pr, settings=pf_settings)
        return [c.__dict__ for c in comments]
    except Exception:
        raise


def review_ensemble(pr: dict[str, Any], settings: Settings) -> list[dict[str, Any]]:
    """Run ensemble review across 3 models, union + dedupe findings."""
    from dataclasses import replace
    
    # Three diverse models from our routes
    models = [
        "deepseek/deepseek-v4.1-flash-1017",
        "z-ai/glm-5.3-flash",
        "baidu/ernie-5.5-flash-preview:free",
    ]
    
    all_findings: list[Comment] = []
    for model in models:
        model_settings = replace(settings, model=model, prompt_version="v11")
        try:
            comments: list[Comment] = review_pr(pr, settings=model_settings)
            all_findings.extend(comments)
        except Exception:
            # If one model fails, continue with others
            continue
    
    # Dedupe by (path, line), keeping highest confidence
    seen: dict[tuple[str, int], Comment] = {}
    for c in all_findings:
        key = (c.path, c.line)
        existing = seen.get(key)
        if existing is None or c.confidence > existing.confidence:
            seen[key] = c
    
    return [c.__dict__ for c in seen.values()]


def review_multi_pass(pr: dict[str, Any], settings: Settings) -> list[dict[str, Any]]:
    """Run multi-pass review (ensemble v11 + verification)."""
    from dataclasses import replace
    mp_settings = replace(settings, pass_mode="multi_pass_v11")
    try:
        comments: list[Comment] = review_pr(pr, settings=mp_settings)
        return [c.__dict__ for c in comments]
    except Exception:
        raise


def match_comments(engine_comments: list[dict[str, Any]], gt_issues: list[dict[str, Any]]) -> int:
    """Count matched comments against ground truth."""
    if not gt_issues:
        return 0
    
    matched = 0
    for ec in engine_comments:
        ec_path = ec.get("path", "")
        ec_line = ec.get("line", 0)
        for gt in gt_issues:
            gt_files = gt.get("files", [])
            if ec_path in gt_files and (gt.get("line") == ec_line or gt.get("line") is None):
                matched += 1
                break
    return matched


def run_probe(
    manifest_path: Path,
    results_path: Path,
    limit: int = 25,
    base_delay: float = 5.0,
    max_delay: float = 60.0,
) -> None:
    """Run the per-file probe with rate limiting."""
    manifest = load_manifest(manifest_path)[:limit]
    
    # Load existing results for resumption
    existing_results: dict[tuple[str, int], ProbeResult] = {}
    if results_path.exists():
        for line in results_path.read_text().strip().split("\n"):
            if line.strip():
                data = json.loads(line)
                key = (data["repo"], data["number"])
                existing_results[key] = ProbeResult(
                    repo=data["repo"],
                    number=data["number"],
                    status=data.get("status", "error"),
                    error=data.get("error"),
                    single_pass_comments=data.get("single_pass_comments", []),
                    per_file_comments=data.get("per_file_comments", []),
                    checklist_comments=data.get("checklist_comments", []),
                    multi_pass_comments=data.get("multi_pass_comments", []),
                    single_pass_matched=data.get("single_pass_matched", 0),
                    per_file_matched=data.get("per_file_matched", 0),
                    checklist_matched=data.get("checklist_matched", 0),
                    multi_pass_matched=data.get("multi_pass_matched", 0),
                    single_pass_gt=data.get("single_pass_gt", 0),
                    per_file_gt=data.get("per_file_gt", 0),
                    checklist_gt=data.get("checklist_gt", 0),
                    multi_pass_gt=data.get("multi_pass_gt", 0),
                    files=data.get("files", 0),
                    latency_seconds=data.get("latency_seconds", 0.0),
                )
    
    settings = Settings.from_env()
    results: list[ProbeResult] = []
    delay = base_delay
    
    for i, entry in enumerate(manifest):
        repo = entry["repo"]
        number = entry["number"]
        key = (repo, number)
        
        if key in existing_results:
            print(f"[{i+1}/{len(manifest)}] {repo}#{number} (resumed)")
            results.append(existing_results[key])
            continue
        
        print(f"[{i+1}/{len(manifest)}] {repo}#{number}...", flush=True)
        start_time = time.time()
        
        try:
            # Fetch PR
            pr = fetch_pr_cached(repo, number)
            files = len(pr.get("files", []))
            gt_issues = pr.get("gt_issues", [])
            
            # Single-pass review
            single_comments = review_single_pass(pr, settings)
            single_matched = match_comments(single_comments, gt_issues)
            
            # Per-file review (for comparison)
            per_file_comments = review_per_file(pr, settings)
            per_file_matched = match_comments(per_file_comments, gt_issues)
            
            # Ensemble v11 review (new)
            ensemble_comments = review_ensemble(pr, settings)
            ensemble_matched = match_comments(ensemble_comments, gt_issues)
            
            # Multi-pass v11 review (new)
            multi_pass_comments = review_multi_pass(pr, settings)
            multi_pass_matched = match_comments(multi_pass_comments, gt_issues)
            
            latency = time.time() - start_time
            
            result = ProbeResult(
                repo=repo,
                number=number,
                status="ok",
                single_pass_comments=single_comments,
                per_file_comments=per_file_comments,
                checklist_comments=ensemble_comments,
                multi_pass_comments=multi_pass_comments,
                single_pass_matched=single_matched,
                per_file_matched=per_file_matched,
                checklist_matched=ensemble_matched,
                multi_pass_matched=multi_pass_matched,
                single_pass_gt=len(gt_issues),
                per_file_gt=len(gt_issues),
                checklist_gt=len(gt_issues),
                multi_pass_gt=len(gt_issues),
                files=files,
                latency_seconds=latency,
            )
            results.append(result)
            save_results(results, results_path)
            
            print(f"  ✓ single={len(single_comments)} per_file={len(per_file_comments)} ensemble={len(ensemble_comments)} multi_pass={len(multi_pass_comments)} "
                  f"matched={single_matched}/{per_file_matched}/{ensemble_matched}/{multi_pass_matched} gt={len(gt_issues)} "
                  f"files={files} latency={latency:.1f}s", flush=True)
            
            # Reset delay on success
            delay = base_delay
            
        except Exception as e:
            error_str = str(e)
            print(f"  ✗ Error: {error_str[:100]}", flush=True)
            result = ProbeResult(
                repo=repo,
                number=number,
                status="error",
                error=error_str,
                latency_seconds=time.time() - start_time,
            )
            results.append(result)
            save_results(results, results_path)
            
            # Increase delay on error
            delay = min(delay * 2, max_delay)
        
        # Rate limiting
        if i < len(manifest) - 1:
            print(f"  Sleeping {delay:.1f}s...", flush=True)
            time.sleep(delay + random.uniform(0, 1))
    
    # Final save
    save_results(results, results_path)
    print(f"\nProbe complete: {len(results)} PRs processed")
    
    # Summary
    ok_count = sum(1 for r in results if r.status == "ok")
    error_count = sum(1 for r in results if r.status == "error")
    total_comments = sum(len(r.single_pass_comments) for r in results)
    total_matched = sum(r.single_pass_matched for r in results)
    total_gt = sum(r.single_pass_gt for r in results)
    
    print(f"\nSummary:")
    print(f"  OK: {ok_count}, Errors: {error_count}")
    print(f"  Total comments: {total_comments}")
    print(f"  Total matched: {total_matched}/{total_gt}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Week 16 per-file probe")
    parser.add_argument("--manifest", type=Path, required=True, help="Manifest JSONL")
    parser.add_argument("--out", type=Path, required=True, help="Output JSONL")
    parser.add_argument("--limit", type=int, default=25, help="Max PRs to process")
    parser.add_argument("--base-delay", type=float, default=5.0, help="Base delay between PRs")
    parser.add_argument("--max-delay", type=float, default=60.0, help="Max delay on errors")
    args = parser.parse_args()
    
    run_probe(
        manifest_path=args.manifest,
        results_path=args.out,
        limit=args.limit,
        base_delay=args.base_delay,
        max_delay=args.max_delay,
    )


if __name__ == "__main__":
    main()
