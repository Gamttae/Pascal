#!/usr/bin/env python3
"""Week 19 probe: prompt v11 (relaxed) vs v9 (strict) on 25-PR sample.

GT comes from the manifest (extracted from the v13 cohort), not from
fetch_pr. Matching uses the same file/line rule as eval/match.py and
reports both all-GT and finding-class GT recall.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent))

from engine.reviewer import review_pr, review_multi_agent
from engine.config import Settings
from engine.schema import Comment
from ingest.pull_requests import fetch_pr
from gt_composition import classify as classify_gt_issue


@dataclass
class ProbeResult:
    repo: str
    number: int
    status: str
    error: str | None = None
    v9_comments: list[dict[str, Any]] = field(default_factory=list)
    v11_comments: list[dict[str, Any]] = field(default_factory=list)
    ensemble_v11_comments: list[dict[str, Any]] = field(default_factory=list)
    multi_pass_v11_comments: list[dict[str, Any]] = field(default_factory=list)
    multi_agent_comments: list[dict[str, Any]] = field(default_factory=list)
    v9_matched: int = 0
    v11_matched: int = 0
    ensemble_v11_matched: int = 0
    multi_pass_v11_matched: int = 0
    multi_agent_matched: int = 0
    v9_gt: int = 0
    v11_gt: int = 0
    ensemble_v11_gt: int = 0
    multi_pass_v11_gt: int = 0
    multi_agent_gt: int = 0
    v9_finding_gt: int = 0
    v11_finding_gt: int = 0
    ensemble_v11_finding_gt: int = 0
    multi_pass_v11_finding_gt: int = 0
    multi_agent_finding_gt: int = 0
    v9_matched_finding: int = 0
    v11_matched_finding: int = 0
    ensemble_v11_matched_finding: int = 0
    multi_pass_v11_matched_finding: int = 0
    multi_agent_matched_finding: int = 0
    latency_seconds: float = 0.0


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(l) for l in path.read_text().strip().split("\n") if l.strip()]


def save_results(results: list[ProbeResult], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        for r in results:
            f.write(json.dumps({
                "repo": r.repo,
                "number": r.number,
                "status": r.status,
                "error": r.error,
                "v9_comments": r.v9_comments,
                "v11_comments": r.v11_comments,
                "ensemble_v11_comments": r.ensemble_v11_comments,
                "multi_pass_v11_comments": r.multi_pass_v11_comments,
                "multi_agent_comments": r.multi_agent_comments,
                "v9_matched": r.v9_matched,
                "v11_matched": r.v11_matched,
                "ensemble_v11_matched": r.ensemble_v11_matched,
                "multi_pass_v11_matched": r.multi_pass_v11_matched,
                "multi_agent_matched": r.multi_agent_matched,
                "v9_gt": r.v9_gt,
                "v11_gt": r.v11_gt,
                "ensemble_v11_gt": r.ensemble_v11_gt,
                "multi_pass_v11_gt": r.multi_pass_v11_gt,
                "multi_agent_gt": r.multi_agent_gt,
                "v9_finding_gt": r.v9_finding_gt,
                "v11_finding_gt": r.v11_finding_gt,
                "ensemble_v11_finding_gt": r.ensemble_v11_finding_gt,
                "multi_pass_v11_finding_gt": r.multi_pass_v11_finding_gt,
                "multi_agent_finding_gt": r.multi_agent_finding_gt,
                "v9_matched_finding": r.v9_matched_finding,
                "v11_matched_finding": r.v11_matched_finding,
                "ensemble_v11_matched_finding": r.ensemble_v11_matched_finding,
                "multi_pass_v11_matched_finding": r.multi_pass_v11_matched_finding,
                "multi_agent_matched_finding": r.multi_agent_matched_finding,
                "latency_seconds": r.latency_seconds,
            }) + "\n")


def fetch_pr_cached(repo: str, number: int) -> dict[str, Any]:
    cache_dir = Path(".cache/pr_cache")
    cache_dir.mkdir(parents=True, exist_ok=True)
    import hashlib
    cache_key = f"{repo}#{number}"
    cache_path = cache_dir / f"{hashlib.sha256(cache_key.encode()).hexdigest()[:16]}.json"
    if cache_path.exists():
        return json.loads(cache_path.read_text())
    pr = fetch_pr(repo, number)
    cache_path.write_text(json.dumps(pr))
    return pr


def review_with_version(pr: dict, settings: Settings, version: str) -> list[dict[str, Any]]:
    try:
        comments: list[Comment] = review_pr(pr, settings=replace(settings, prompt_version=version))
        return [c.__dict__ for c in comments]
    except Exception:
        raise


def review_ensemble(pr: dict, settings: Settings) -> list[dict[str, Any]]:
    """Run ensemble-v11 (3 models, union + dedupe) via the engine dispatch path."""
    try:
        comments: list[Comment] = review_pr(pr, settings=replace(settings, pass_mode="ensemble_v11"))
        return [c.__dict__ for c in comments]
    except Exception:
        raise


def review_multi_pass(pr: dict, settings: Settings) -> list[dict[str, Any]]:
    """Run multi-pass v11 (ensemble gen → verify) via the engine dispatch path."""
    try:
        comments: list[Comment] = review_pr(pr, settings=replace(settings, pass_mode="multi_pass_v11"))
        return [c.__dict__ for c in comments]
    except Exception:
        raise


MODE_BUILDERS = {
    "v9": lambda pr, s: review_with_version(pr, s, "v9"),
    "v11": lambda pr, s: review_with_version(pr, s, "v11"),
    "ensemble_v11": review_ensemble,
    "multi_pass_v11": review_multi_pass,
    "multi_agent": lambda pr, s: review_multi_agent(pr, s),
}


def finding_class_ids(gt_issues: list[dict[str, Any]]) -> set[int]:
    ids = set()
    for gt in gt_issues:
        text = (gt.get("title") or "") + " " + (gt.get("description") or "")
        if classify_gt_issue(text) == "finding":
            ids.add(gt.get("id"))
    return ids


def match_comments(engine_comments: list[dict[str, Any]], gt_issues: list[dict[str, Any]]) -> set:
    """Return set of matched GT issue ids using the real eval/match.py rule.

    The previous version matched any comment on any touched file when
    gt.line is None, which inflated "matched" counts. The real matcher
    requires shared significant tokens (or line proximity), so use it.
    """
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


def run_probe(
    manifest_path: Path,
    results_path: Path,
    limit: int = 25,
    base_delay: float = 3.0,
    max_delay: float = 30.0,
) -> None:
    manifest = load_jsonl(manifest_path)[:limit]

    existing: dict[tuple[str, int], ProbeResult] = {}
    if results_path.exists():
        for data in load_jsonl(results_path):
            key = (data["repo"], data["number"])
            existing[key] = ProbeResult(
                repo=data["repo"], number=data["number"],
                status=data.get("status", "error"), error=data.get("error"),
                v9_comments=data.get("v9_comments", []),
                v11_comments=data.get("v11_comments", []),
                ensemble_v11_comments=data.get("ensemble_v11_comments", []),
                multi_pass_v11_comments=data.get("multi_pass_v11_comments", []),
                v9_matched=data.get("v9_matched", 0),
                v11_matched=data.get("v11_matched", 0),
                ensemble_v11_matched=data.get("ensemble_v11_matched", 0),
                multi_pass_v11_matched=data.get("multi_pass_v11_matched", 0),
                v9_gt=data.get("v9_gt", 0),
                v11_gt=data.get("v11_gt", 0),
                ensemble_v11_gt=data.get("ensemble_v11_gt", 0),
                multi_pass_v11_gt=data.get("multi_pass_v11_gt", 0),
                v9_finding_gt=data.get("v9_finding_gt", 0),
                v11_finding_gt=data.get("v11_finding_gt", 0),
                ensemble_v11_finding_gt=data.get("ensemble_v11_finding_gt", 0),
                multi_pass_v11_finding_gt=data.get("multi_pass_v11_finding_gt", 0),
                v9_matched_finding=data.get("v9_matched_finding", 0),
                v11_matched_finding=data.get("v11_matched_finding", 0),
                ensemble_v11_matched_finding=data.get("ensemble_v11_matched_finding", 0),
                multi_pass_v11_matched_finding=data.get("multi_pass_v11_matched_finding", 0),
                latency_seconds=data.get("latency_seconds", 0.0),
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
        start = time.time()
        try:
            pr = fetch_pr_cached(repo, number)
            gt_issues = entry["gt_issues"]
            fc_ids = finding_class_ids(gt_issues)

            v9_comments = review_with_version(pr, settings, "v9")
            v11_comments = review_with_version(pr, settings, "v11")
            ensemble_comments = MODE_BUILDERS["ensemble_v11"](pr, settings)
            multi_pass_comments = MODE_BUILDERS["multi_pass_v11"](pr, settings)
            multi_agent_comments = MODE_BUILDERS["multi_agent"](pr, settings)

            v9_matched = match_comments(v9_comments, gt_issues)
            v11_matched = match_comments(v11_comments, gt_issues)
            ensemble_matched = match_comments(ensemble_comments, gt_issues)
            multi_pass_matched = match_comments(multi_pass_comments, gt_issues)
            multi_agent_matched = match_comments(multi_agent_comments, gt_issues)

            latency = time.time() - start
            result = ProbeResult(
                repo=repo, number=number, status="ok",
                v9_comments=v9_comments, v11_comments=v11_comments,
                ensemble_v11_comments=ensemble_comments,
                multi_pass_v11_comments=multi_pass_comments,
                multi_agent_comments=multi_agent_comments,
                v9_matched=len(v9_matched), v11_matched=len(v11_matched),
                ensemble_v11_matched=len(ensemble_matched),
                multi_pass_v11_matched=len(multi_pass_matched),
                multi_agent_matched=len(multi_agent_matched),
                v9_gt=len(gt_issues), v11_gt=len(gt_issues),
                ensemble_v11_gt=len(gt_issues), multi_pass_v11_gt=len(gt_issues),
                multi_agent_gt=len(gt_issues),
                v9_finding_gt=len(fc_ids), v11_finding_gt=len(fc_ids),
                ensemble_v11_finding_gt=len(fc_ids), multi_pass_v11_finding_gt=len(fc_ids),
                multi_agent_finding_gt=len(fc_ids),
                v9_matched_finding=len(v9_matched & fc_ids),
                v11_matched_finding=len(v11_matched & fc_ids),
                ensemble_v11_matched_finding=len(ensemble_matched & fc_ids),
                multi_pass_v11_matched_finding=len(multi_pass_matched & fc_ids),
                multi_agent_matched_finding=len(multi_agent_matched & fc_ids),
                latency_seconds=latency,
            )
            results.append(result)
            save_results(results, results_path)
            print(f"  ✓ v9={len(v9_comments)}cmt/{len(v9_matched)}m v11={len(v11_comments)}cmt/{len(v11_matched)}m "
                  f"ens={len(ensemble_comments)}cmt/{len(ensemble_matched)}m mp={len(multi_pass_comments)}cmt/{len(multi_pass_matched)}m "
                  f"ma={len(multi_agent_comments)}cmt/{len(multi_agent_matched)}m "
                  f"gt={len(gt_issues)} (finding={len(fc_ids)}) latency={latency:.1f}s", flush=True)
            delay = base_delay
        except Exception as e:
            error_str = str(e)
            print(f"  ✗ Error: {error_str[:150]}", flush=True)
            result = ProbeResult(
                repo=repo, number=number, status="error", error=error_str,
                latency_seconds=time.time() - start,
            )
            results.append(result)
            save_results(results, results_path)
            delay = min(delay * 2, max_delay)

        if i < len(manifest) - 1:
            print(f"  Sleeping {delay:.1f}s...", flush=True)
            time.sleep(delay + random.uniform(0, 1))

    save_results(results, results_path)

    # Summary
    ok = [r for r in results if r.status == "ok"]
    print(f"\nProbe complete: {len(results)} PRs (ok={len(ok)}, error={len(results)-len(ok)})")
    for label, cmt_key, matched_key, gt_key, fc_key in [
        ("v9", "v9_comments", "v9_matched", "v9_gt", "v9_finding_gt"),
        ("v11", "v11_comments", "v11_matched", "v11_gt", "v11_finding_gt"),
        ("ensemble_v11", "ensemble_v11_comments", "ensemble_v11_matched", "ensemble_v11_gt", "ensemble_v11_finding_gt"),
        ("multi_pass_v11", "multi_pass_v11_comments", "multi_pass_v11_matched", "multi_pass_v11_gt", "multi_pass_v11_finding_gt"),
        ("multi_agent", "multi_agent_comments", "multi_agent_matched", "multi_agent_gt", "multi_agent_finding_gt"),
    ]:
        cmt = sum(len(getattr(r, cmt_key, [])) for r in ok)
        matched = sum(getattr(r, matched_key, 0) for r in ok)
        gt = sum(getattr(r, gt_key, 0) for r in ok)
        mf = sum(getattr(r, matched_key + "_finding", 0) for r in ok)
        mgt = sum(getattr(r, fc_key, 0) for r in ok)
        prec = matched / cmt if cmt else 0.0
        rec = matched / gt if gt else 0.0
        fprec = mf / cmt if cmt else 0.0
        frec = mf / mgt if mgt else 0.0
        print(f"  {label}: comments={cmt} matched={matched}/{gt} precision={prec:.3f} recall={rec:.3f} "
              f"| finding-class matched={mf}/{mgt} f-precision={fprec:.3f} f-recall={frec:.3f}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Week 19 v9 vs v11 probe")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=25)
    parser.add_argument("--base-delay", type=float, default=3.0)
    parser.add_argument("--max-delay", type=float, default=30.0)
    args = parser.parse_args()
    run_probe(args.manifest, args.out, args.limit, args.base_delay, args.max_delay)


if __name__ == "__main__":
    main()
