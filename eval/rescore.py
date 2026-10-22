"""Re-score an existing results file against fixed ground-truth extraction
and matching, without re-running the model.

The first benchmark run had two scoring defects, both fixed in
`eval.gt_review` and `eval.benchmark` after an independent audit:

1. `eval.gt_review.review_body_issues` dropped any review body whose text
   merely *started* with an approval-ish word, discarding substantive
   findings ("Nice catch, but this breaks on Windows") — understating the
   human-comment denominator and mislabeling PRs as no-ground-truth.
2. The matcher's "within LINE_TOLERANCE of a fix hunk" rule was fed the
   positions of the *human review comments* instead of real diff hunks,
   so any engine comment within 50 lines of a human comment on the same
   file counted as a match with zero textual agreement.

This module re-derives every record from the stored engine comments:
fetch each PR's live review data (the engine comments themselves are
never regenerated — no LLM calls, no cost), re-extract ground truth with
the fixed filter, re-match against the recorded PR base/head, and recompute
metrics. Results without both source refs, or whose refs have moved, are
not comparable and are recorded as per-PR errors.

    unset PYTHONPATH
    .venv/bin/python -m eval.rescore data/results-final.jsonl \
        --out data/results-rescored.jsonl --workers 4
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from engine.schema import Comment
from eval import benchmark as bench
from ingest.pull_requests import fetch_pr


def _comment_from_dict(d: dict) -> Comment:
    return Comment(path=d["path"], line=d["line"], severity=d["severity"],
                   category=d["category"], title=d["title"], body=d["body"],
                   confidence=d["confidence"])


def rescore_one(rec: dict) -> dict:
    repo, number = rec["repo"], rec["number"]
    expected_refs = (rec.get("repo_base_sha"), rec.get("repo_head_sha"))
    if not all(expected_refs):
        raise ValueError("stored result lacks repo_base_sha or repo_head_sha")
    pr = fetch_pr(repo, number)
    actual_refs = (pr.get("base_sha"), pr.get("head_sha"))
    if actual_refs != expected_refs:
        raise ValueError(
            "PR base/head changed since benchmark; refusing source-drift re-score"
        )
    pr["line_comments"] = [c for c in pr.get("line_comments", [])
                           if not bench._is_bot(c.get("user", ""))]
    pr["reviews"] = [r for r in pr.get("reviews", [])
                     if not bench._is_bot(r.get("user", ""))]
    comments = [_comment_from_dict(c) for c in rec.get("engine_comments", [])]
    return bench.score_pr(pr, comments, repo, number,
                          rec.get("model", ""), rec.get("min_confidence", 0.0),
                          rec.get("reasoning"))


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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("results", help="existing results JSONL to re-score")
    ap.add_argument("--out", required=True, help="output JSONL for re-scored records")
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args(argv)

    recs = [json.loads(line) for line in Path(args.results).read_text().splitlines()
            if line.strip()]
    done = load_done(Path(args.out))
    todo = [r for r in recs if (r["repo"], r["number"]) not in done]
    print(f"{len(recs)} in source, {len(done)} already re-scored, "
          f"{len(todo)} to do", flush=True)

    lock = threading.Lock()
    processed = 0
    with Path(args.out).open("a") as fh, \
            ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(rescore_one, r): r for r in todo}
        for fut in as_completed(futures):
            rec = futures[fut]
            try:
                out = fut.result()
            except Exception as e:  # noqa: BLE001 — per-PR failure must not kill the run
                out = {"repo": rec["repo"], "number": rec["number"],
                       "status": "error", "error": f"{type(e).__name__}: {e}"}
            with lock:
                fh.write(json.dumps(out) + "\n")
                fh.flush()
                processed += 1
                print(f"  [{processed}/{len(todo)}] {out['repo']}#{out['number']}"
                      f" status={out['status']}"
                      f" comments={len(out.get('engine_comments', []))}"
                      f" gt={out.get('metrics', {}).get('gt_issues', 0)}",
                      flush=True)
                if processed % 25 == 0 or processed == len(todo):
                    print(f"  {processed}/{len(todo)} done", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
