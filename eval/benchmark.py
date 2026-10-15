"""Scale benchmark: blind review of many PRs, scored against human review
comments.

For each PR in a manifest:
  1. fetch the PR (title, body, files, review comments) via gh — the engine
     NEVER sees the review comments; they are ground truth only,
  2. review it with engine.reviewer (LLM responses cached per model+prompt),
  3. score engine comments against human review comments,
  4. append the full record to a results JSONL.

Resumable: PRs already present in the results file are skipped. Per-PR
errors are recorded, never raised. Bounded thread pool (gh + LLM calls are
IO-bound; the client retries rate limits with backoff).

    unset PYTHONPATH
    .venv/bin/python -m eval.benchmark --manifest data/manifest.jsonl \
        --out data/results.jsonl --workers 4 --limit 200
    .venv/bin/python -m eval.benchmark --aggregate data/results.jsonl
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from engine.config import Settings
from engine.reviewer import review_pr
from engine.schema import Comment
from eval import gt_review
from eval.match import match_all
from eval.metrics import evaluate
from ingest.pull_requests import fetch_pr

BOT_LOGINS = {
    "dependabot[bot]", "dependabot-preview[bot]", "github-actions[bot]",
    "coderabbitai[bot]", "greptile[bot]", "codecov[bot]", "sonarcloud[bot]",
    "renovate[bot]", "stale[bot]", "github-code-scanning[bot]",
}


def _is_bot(login: str) -> bool:
    return login in BOT_LOGINS or login.endswith("[bot]")


def _comment_dict(c) -> dict:
    return {"path": c.path, "line": c.line, "severity": c.severity,
            "category": c.category, "title": c.title, "body": c.body,
            "confidence": c.confidence}


def load_done(path: Path) -> set[tuple[str, int]]:
    if not path.exists():
        return set()
    done = set()
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        done.add((rec["repo"], rec["number"]))
    return done


def load_manifest(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def score_pr(pr: dict, comments: list[Comment], repo: str, number: int,
             model: str, min_confidence: float,
             reasoning: str | None) -> dict:
    """Ground-truth extraction + matching + metrics for one reviewed PR.

    Shared by process_one (live run) and eval.rescore (offline re-scoring
    of an existing results file) so the two cannot disagree about the GT
    filter, hunk source, or record shape.
    """
    issues = gt_review.all_issues(pr)
    base = {"repo": repo, "number": number, "title": pr.get("title", ""),
            "model": model, "min_confidence": min_confidence,
            "reasoning": reasoning,
            "engine_comments": [_comment_dict(c) for c in comments]}
    if not issues:
        base["status"] = "no-ground-truth"
        return base
    pairs = match_all(comments, issues)
    matched_ids = {(i.pr, i.id) for _, i in pairs}
    per_pr, _ = evaluate({number: comments}, issues, [number])
    m = per_pr[0]
    base.update({
        "status": "ok",
        "gt_issues": [
            {"id": i.id, "kind": "line" if i.id.startswith("lc") else "body",
             "severity": i.severity, "title": i.title, "description": i.description,
             "files": sorted(i.candidate_files),
             "matched": (i.pr, i.id) in matched_ids}
            for i in issues
        ],
        "matched": [{"comment": _comment_dict(c), "issue_id": i.id} for c, i in pairs],
        "metrics": {"engine_comments": m.engine_comments, "matched": m.matched,
                    "nits": m.nits, "gt_issues": m.gt_issues,
                    "matched_gt": m.matched_gt,
                    "precision": m.precision, "recall": m.recall},
    })
    return base


def process_one(entry: dict, settings: Settings) -> dict:
    repo, number = entry["repo"], entry["number"]
    pr = fetch_pr(repo, number)
    pr["line_comments"] = [c for c in pr.get("line_comments", [])
                           if not _is_bot(c.get("user", ""))]
    pr["reviews"] = [r for r in pr.get("reviews", [])
                     if not _is_bot(r.get("user", ""))]
    comments = review_pr(pr, settings)
    return score_pr(pr, comments, repo, number, settings.model,
                    settings.min_confidence, settings.reasoning)


def run(manifest_path: str, out_path: str, workers: int, limit: int | None) -> int:
    manifest = load_manifest(Path(manifest_path))
    done = load_done(Path(out_path))
    todo = [e for e in manifest if (e["repo"], e["number"]) not in done]
    if limit is not None:  # `if limit:` would treat --limit 0 as no limit
        todo = todo[:limit]
    print(f"{len(manifest)} in manifest, {len(done)} done, {len(todo)} to do",
          flush=True)
    settings = Settings.from_env()
    lock = threading.Lock()
    processed = 0
    # Create the output directory: iteration runs write to fresh paths
    # (data/iterations/<tag>.jsonl) and the plan's Week-1 command must
    # not crash on a missing parent.
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    with Path(out_path).open("a") as fh, \
            ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(process_one, e, settings): e for e in todo}
        for fut in as_completed(futures):
            entry = futures[fut]
            try:
                rec = fut.result()
            except Exception as e:  # noqa: BLE001 — per-PR failure must not kill the run
                rec = {"repo": entry["repo"], "number": entry["number"],
                       "status": "error", "error": f"{type(e).__name__}: {e}"}
            with lock:
                fh.write(json.dumps(rec) + "\n")
                fh.flush()
                processed += 1
                # Heartbeat per PR: a stalled run (provider queue wedge, blocked
                # append) must be visible in the log, not just an absent file.
                print(f"  [{processed}/{len(todo)}] {rec['repo']}#{rec['number']}"
                      f" status={rec['status']} comments={len(rec.get('engine_comments', []))}",
                      flush=True)
                if processed % 25 == 0 or processed == len(todo):
                    print(f"  {processed}/{len(todo)} done", flush=True)
    return 0


def aggregate(results_path: str) -> int:
    recs = [json.loads(line) for line in Path(results_path).read_text().splitlines()
            if line.strip()]
    ok = [r for r in recs if r.get("status") == "ok"]
    errs = [r for r in recs if r.get("status") == "error"]
    nogt = [r for r in recs if r.get("status") == "no-ground-truth"]
    if not ok:
        print(f"no scored PRs (ok={len(ok)} errors={len(errs)} "
              f"no-ground-truth={len(nogt)})")
        return 1

    total_engine = sum(r["metrics"]["engine_comments"] for r in ok)
    total_matched = sum(r["metrics"]["matched"] for r in ok)
    total_gt = sum(r["metrics"]["gt_issues"] for r in ok)
    total_matched_gt = sum(r["metrics"]["matched_gt"] for r in ok)
    total_nits = sum(r["metrics"]["nits"] for r in ok)
    med = statistics.median(r["metrics"]["engine_comments"] for r in ok)
    precision = total_matched / total_engine if total_engine else 0.0
    recall = total_matched_gt / total_gt if total_gt else 0.0
    print(f"scored PRs: {len(ok)}  (errors: {len(errs)}, no-ground-truth: {len(nogt)})")
    print(f"engine comments: {total_engine}  matched: {total_matched}  "
          f"nits: {total_nits}")
    print(f"human comments: {total_gt}  matched: {total_matched_gt}")
    print(f"precision (ours vs humans): {precision:.3f}")
    print(f"recall (humans we caught):  {recall:.3f}")
    print(f"median comments/PR: {med:.1f}   nit rate: "
          f"{total_nits / total_engine if total_engine else 0:.3f}")

    by_repo: dict[str, list[dict]] = {}
    for r in ok:
        by_repo.setdefault(r["repo"], []).append(r)
    print(f"\n{'repo':28s} {'PRs':>4s} {'ours':>5s} {'matched':>7s} "
          f"{'prec':>6s} {'humans':>6s} {'recall':>6s}")
    for repo, rs in sorted(by_repo.items()):
        e = sum(r["metrics"]["engine_comments"] for r in rs)
        m_ = sum(r["metrics"]["matched"] for r in rs)
        g = sum(r["metrics"]["gt_issues"] for r in rs)
        mg = sum(r["metrics"]["matched_gt"] for r in rs)
        print(f"{repo:28s} {len(rs):>4d} {e:>5d} {m_:>7d} "
              f"{m_ / e if e else 0:>6.3f} {g:>6d} {mg / g if g else 0:>6.3f}")

    # unmatched engine comments: either noise or true positives humans missed
    unmatched = []
    for r in ok:
        matched_titles = {mc["comment"]["title"] for mc in r.get("matched", [])}
        for c in r["engine_comments"]:
            if c["title"] not in matched_titles:
                unmatched.append((r["repo"], r["number"], c))
    print(f"\nunmatched engine comments (noise OR humans-missed): {len(unmatched)}")
    for repo, number, c in unmatched[:15]:
        print(f"  [{repo}#{number}] {c['severity']}/{c['category']} "
              f"conf {c['confidence']:.2f} {c['title']}")
        print(f"    {c['body'][:160]}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest", help="JSONL of candidate PRs (repo, number)")
    ap.add_argument("--out", default="data/results.jsonl")
    ap.add_argument("--aggregate", help="aggregate an existing results JSONL")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--limit", type=int, default=None)
    args = ap.parse_args(argv)
    if args.aggregate:
        return aggregate(args.aggregate)
    if not args.manifest:
        ap.error("--manifest required unless --aggregate")
    return run(args.manifest, args.out, args.workers, args.limit)


if __name__ == "__main__":
    sys.exit(main())
