#!/usr/bin/env python3
"""Diagnostic: where do findings die?

Runs the real pipeline for N PRs and counts findings at each stage, so the
recall bottleneck is located rather than guessed:

    raw model JSON items -> parsed Comment -> line-filtered -> gated
    -> matched against GT

Costs one LLM call per PR (cached answers are reused when the key matches).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent))

from engine import gate as gate_mod
from engine import reviewer as rv
from engine.config import Settings


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text().strip().split("\n") if l.strip()]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", type=Path, required=True)
    ap.add_argument("--limit", type=int, default=5)
    ap.add_argument("--prompt", default="v11")
    args = ap.parse_args()

    settings = Settings.from_env()
    manifest = load_jsonl(args.manifest)[: args.limit]

    from engine.client import chat
    from ingest.pull_requests import fetch_pr
    from eval.ground_truth import GroundTruthIssue
    from eval.match import match_all

    tot = dict(raw=0, parsed=0, lined=0, gated=0, gt=0, matched=0)
    rejected_reasons: dict[str, int] = {}
    zero_prs = 0

    for entry in manifest:
        repo, number = entry["repo"], entry["number"]
        pr = fetch_pr(repo, number, include_context=False)

        if args.prompt == "v11":
            build = rv.build_messages_v11
        else:
            build = rv.build_messages
        messages = build(pr.get("title", ""), pr.get("body") or "", pr.get("files", []))
        text = chat(messages, settings, args.prompt)

        # raw JSON item count (what the model actually emitted)
        raw = text.strip()
        try:
            start, end = raw.index("["), raw.rindex("]") + 1
            items = json.loads(raw[start:end])
            n_raw = len(items) if isinstance(items, list) else 0
        except Exception:
            n_raw = 0

        parsed = [
            c
            for c in (rv.to_comment(d) for d in rv.parse_findings_v8(text, pr))
            if c is not None
        ]
        lined, rejected = gate_mod.filter_added_line_comments(parsed, pr.get("files") or [])
        gated = gate_mod.apply_gate(
            lined,
            settings.min_confidence,
            settings.allow_nits,
            settings.category_thresholds,
        )

        for r in rejected:
            rejected_reasons[r["reason"]] = rejected_reasons.get(r["reason"], 0) + 1

        issues = [
            GroundTruthIssue(
                pr=0,
                id=gt.get("id", ""),
                title=gt.get("title", ""),
                description=gt.get("description", ""),
                severity=gt.get("severity", "nit"),
                candidate_files=set(gt.get("files", [])),
                line=gt.get("line"),
            )
            for gt in entry.get("gt_issues", [])
        ]
        matched = len(match_all(gated, issues)) if issues else 0

        tot["raw"] += n_raw
        tot["parsed"] += len(parsed)
        tot["lined"] += len(lined)
        tot["gated"] += len(gated)
        tot["gt"] += len(issues)
        tot["matched"] += matched
        if not gated:
            zero_prs += 1

        print(
            f"{repo}#{number}: raw={n_raw} parsed={len(parsed)} "
            f"lined={len(lined)} gated={len(gated)} matched={matched} gt={len(issues)}"
        )
        for r in rejected[:3]:
            print(f"    rejected/{r['reason']}: {r['title'][:55]}")

    print()
    print(
        f"TOTAL raw={tot['raw']} parsed={tot['parsed']} lined={tot['lined']} "
        f"gated={tot['gated']} matched={tot['matched']}/{tot['gt']}"
    )
    if tot["gt"]:
        print(
            f"recall={tot['matched']/tot['gt']:.3f} "
            f"precision={tot['matched']/tot['gated'] if tot['gated'] else 0:.3f}"
        )
    print(f"rejected reasons: {rejected_reasons}")
    print(f"PRs with zero gated findings: {zero_prs}/{len(manifest)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
