#!/usr/bin/env python3
"""Week 27 diagnostic: does the gate (not the model) drop findings?

For the 24-PR cached set, fetch each PR's RAW v11 output from the response
cache (zero new LLM calls), re-parse, re-gate at a lower min_confidence,
and re-match with the fixed candidate_files matcher.

Question: does lowering min_confidence 0.5 -> 0.3 recover gate-rejected
findings and raise recall?
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent))

from engine import cache
from engine import reviewer as rv
from engine.config import Settings
from engine.gate import apply_gate, filter_added_line_comments
from engine.schema import Comment
from eval.ground_truth import GroundTruthIssue
from eval.match import match_all
from scripts.gt_composition import classify


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text().strip().split("\n") if l.strip()]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", type=Path, required=True)
    ap.add_argument("--cached", type=Path, required=True, help="probe jsonl with v11_comments")
    ap.add_argument("--threshold", type=float, default=0.3)
    ap.add_argument("--allow-nits", action="store_true")
    args = ap.parse_args()

    settings = Settings.from_env()
    cached = [json.loads(l) for l in args.cached.read_text().splitlines() if l.strip()]
    pr_cache = {}
    for r in cached:
        if r.get("status") == "ok" and r.get("v11_comments"):
            pr_cache[(r["repo"], r["number"])] = r

    manifest = load_jsonl(args.manifest)
    pr_map = {(m["repo"], m["number"]): m for m in manifest}

    from ingest.pull_requests import fetch_pr

    tot = dict(raw=0, gated=0, matched=0, gt=0, finding=0, fmatched=0)
    hit = 0
    miss = 0

    for (repo, num), r in pr_map.items():
        if (repo, num) not in pr_cache:
            continue
        pm = pr_map[(repo, num)]
        gt_issues = pm.get("gt_issues", [])
        if not gt_issues:
            continue

        pr = fetch_pr(repo, num)
        messages = rv.build_messages_v11(
            pr.get("title", ""), pr.get("body") or "", pr.get("files", [])
        )

        # Find cached raw output for any route member. Probes ran v11.
        raw = None
        for member in settings.routes[0].models:
            key = cache.cache_key(member, "v11", settings.reasoning, messages)
            hit_txt = cache.read(key)
            if hit_txt is not None:
                raw, hit, miss = hit_txt, hit + 1, miss
                break
        if raw is None:
            miss += 1
            continue

        parsed = [c for c in (rv.to_comment(d) for d in rv.parse_findings_v8(raw, pr)) if c]
        lined, _ = filter_added_line_comments(parsed, pr.get("files") or [])
        gated = apply_gate(lined, args.threshold, args.allow_nits, settings.category_thresholds)

        # All changed files in the PR (fixed candidate_files).
        all_changed = {f["path"] for f in pr.get("files", []) if f.get("path")}
        issues = []
        fc = set()
        for g in gt_issues:
            issues.append(GroundTruthIssue(
                pr=0, id=g.get("id", ""), title=g.get("title", ""),
                description=g.get("description", ""), severity=g.get("severity", "nit"),
                candidate_files=all_changed, line=g.get("line")))
            if classify((g.get("title") or "") + " " + (g.get("description") or "")) == "finding":
                fc.add(g.get("id"))
        pairs = match_all(gated, issues)
        matched = {i.id for _, i in pairs}

        tot["raw"] += len(parsed)
        tot["gated"] += len(gated)
        tot["matched"] += len(matched)
        tot["gt"] += len(issues)
        tot["finding"] += len(fc)
        tot["fmatched"] += len(matched & fc)

    print(f"cache hit={hit} miss={miss}")
    print(f"threshold={args.threshold} allow_nits={args.allow_nits}")
    print(f"raw={tot['raw']} gated={tot['gated']} matched={tot['matched']}/{tot['gt']} "
          f"recall={tot['matched']/tot['gt'] if tot['gt'] else 0:.3f} "
          f"prec={tot['matched']/tot['gated'] if tot['gated'] else 0:.3f} | "
          f"finding={tot['fmatched']}/{tot['finding']} "
          f"frecall={tot['fmatched']/tot['finding'] if tot['finding'] else 0:.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())