"""End-to-end benchmark run.

    unset PYTHONPATH
    .venv/bin/python -m eval.run \
        --repo alexyaoyang/Olympus \
        --benchmark-prs 39,40,41 --summary-pr 44 \
        --change "baseline"

Reads data/prs.jsonl (aborts with a hint if missing), reviews each benchmark
PR, scores against the ground truth (summary PR body + inline comments),
writes reports/eval-<ts>-<model>.md, and appends one row to
reports/iteration-log.md. Prints the table and the pass/fail bar.

"""
from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path

from engine.config import Settings
from engine.reviewer import review_pr
from eval.ground_truth import (attach_candidate_files, inline_comment_issues,
                               parse_summary_body, summary_diff_hunks)
from eval.metrics import Aggregate, bar_report, evaluate
from ingest.pull_requests import fetch_pr_diff

DATA = Path("data/prs.jsonl")
REPORTS = Path("reports")
LOG = REPORTS / "iteration-log.md"
LOG_HEADER = ("| timestamp | change | model | min-conf | precision | recall | "
              "comments/PR (median) | critical | nit rate |\n"
              "|---|---|---|---|---|---|---|---|---|\n")


def load_prs(path: Path) -> dict[int, dict]:
    return {rec["number"]: rec for rec in
            (json.loads(line) for line in path.read_text().splitlines() if line.strip())}


def run(args) -> int:
    REPORTS.mkdir(exist_ok=True)
    if not DATA.exists():
        raise SystemExit(f"{DATA} missing — run ingest.pull_requests first")
    prs = load_prs(DATA)
    summary = prs[args.summary_pr]
    summary_diff = fetch_pr_diff(args.repo, args.summary_pr)
    hunk_lines = summary_diff_hunks(summary_diff)

    issues = parse_summary_body(summary["body"])
    attach_candidate_files(issues, summary_diff, prs)
    issues += inline_comment_issues(prs)

    settings = Settings.from_env(model=args.model,
                                 min_confidence=args.min_confidence,
                                 allow_nits=args.allow_nits)
    args.model = settings.model  # effective model (CLI -> env -> default) for reports
    comments_by_pr = {n: review_pr(prs[n], settings) for n in args.benchmark_prs}
    per_pr, agg = evaluate(comments_by_pr, issues, hunk_lines, args.benchmark_prs)

    ts = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")
    model_slug = args.model.replace("/", "-").replace(":", "-")
    report = REPORTS / f"eval-{ts}-{model_slug}.md"
    report.write_text(render_report(report.name, args, per_pr, agg, comments_by_pr))
    append_log(ts, args, agg)

    print_table(per_pr, agg)
    print_bar(agg)
    print(f"report: {report}")
    return 0


def render_report(name, args, per_pr, agg, comments_by_pr) -> str:
    lines = [
        f"# Eval: {name}",
        "",
        f"- model: `{args.model}`",
        f"- min_confidence: {args.min_confidence}, allow_nits: {args.allow_nits}",
        f"- benchmark PRs: {args.benchmark_prs}, ground truth: "
        f"PR #{args.summary_pr} body + inline comments",
        "",
        "| PR | engine comments | matched | precision | nits | gt issues | matched gt | recall |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for m in per_pr:
        p = f"{m.precision:.2f}" if m.precision is not None else "n/a"
        r = f"{m.recall:.2f}" if m.recall is not None else "n/a"
        lines.append(f"| {m.pr} | {m.engine_comments} | {m.matched} | {p} | "
                     f"{m.nits} | {m.gt_issues} | {m.matched_gt} | {r} |")
    lines += [
        "",
        f"aggregate: precision={agg.precision:.2f} recall={agg.recall:.2f} "
        f"median_comments_per_pr={agg.median_comments_per_pr:.1f} "
        f"critical={agg.matched_critical}/{agg.gt_critical} nit_rate={agg.nit_rate:.2f}",
        "",
        "## Bar",
        "",
    ]
    for name_, actual, required, ok in bar_report(agg):
        lines.append(f"- [{'x' if ok else ' '}] {name_}: {actual} (required {required})")
    lines += ["", "## Engine comments", ""]
    for pr, comments in comments_by_pr.items():
        lines.append(f"### PR {pr}")
        for c in comments:
            lines.append(f"- `{c.path}:{c.line}` [{c.severity}/{c.category}, "
                         f"conf {c.confidence:.2f}] {c.title} — {c.body}")
        lines.append("")
    return "\n".join(lines)


def append_log(ts: str, args, agg: Aggregate) -> None:
    if not LOG.exists():
        LOG.write_text(LOG_HEADER)
    change = getattr(args, "change", "run")
    LOG.open("a").write(
        f"| {ts} | {change} | {args.model} | {args.min_confidence} | "
        f"{agg.precision:.2f} | {agg.recall:.2f} | {agg.median_comments_per_pr:.1f} | "
        f"{agg.matched_critical}/{agg.gt_critical} | {agg.nit_rate:.2f} |\n")


def print_table(per_pr, agg) -> None:
    print(f"{'PR':>4} {'engine':>6} {'matched':>7} {'prec':>5} {'nits':>4} "
          f"{'gt':>3} {'m-gt':>4} {'recall':>6}")
    for m in per_pr:
        p = f"{m.precision:.2f}" if m.precision is not None else "n/a"
        r = f"{m.recall:.2f}" if m.recall is not None else "n/a"
        print(f"{m.pr:>4} {m.engine_comments:>6} {m.matched:>7} {p:>5} {m.nits:>4} "
              f"{m.gt_issues:>3} {m.matched_gt:>4} {r:>6}")
    print(f"AGG  precision={agg.precision:.2f} recall={agg.recall:.2f} "
          f"median={agg.median_comments_per_pr:.1f}/PR "
          f"critical={agg.matched_critical}/{agg.gt_critical} "
          f"nit_rate={agg.nit_rate:.2f}")


def print_bar(agg) -> None:
    print("bar:")
    for name, actual, required, ok in bar_report(agg):
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}: {actual} (required {required})")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", default="alexyaoyang/Olympus")
    ap.add_argument("--benchmark-prs", default="39,40,41",
                    help="comma-separated PR numbers to review")
    ap.add_argument("--summary-pr", type=int, default=44,
                    help="PR whose body enumerates the ground-truth findings")
    ap.add_argument("--model", default=None, help="override REVIEW_MODEL")
    ap.add_argument("--min-confidence", type=float, default=None)
    ap.add_argument("--allow-nits", action="store_true")
    ap.add_argument("--change", default="run",
                    help="one-line description for the iteration log")
    args = ap.parse_args(argv)
    args.benchmark_prs = [int(x) for x in args.benchmark_prs.split(",") if x.strip()]
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
