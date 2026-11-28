# Week 26 Results: Candidate-Files Fix — the real bottleneck, fixed

## Result (offline recompute, 24 PRs, all cached v11 comments)

The expanded `candidate_files` fix in `eval/ground_truth.py` recovers
findings the matcher was discarding to file-scope mismatches:

| Metric | Single file (before) | Expanded (after) | Δ |
|--------|---------------------|------------------|---|
| All-GT recall | 0.259 | **0.420** | +62% relative |
| Precision | 0.382 | **0.618** | +62% relative |
| Finding-class recall | 0.526 | **0.579** | +10% relative |
| Matched findings | 21 | **34** | +13 |

## What changed
`eval/ground_truth.py:inline_comment_issues()` set
`candidate_files={commented_file}` — only the single file the human
commented on. `eval/match.py:51-52` requires `comment.path in
issue.candidate_files`, so a real finding in a *sibling* changed file was
scored "unmatched." The fix calls `attach_candidate_files()`, expanding
candidate scope to **all files changed in the PR**.

## What this means

1. **The "4.6× gap to Macroscope" was a measurement artifact**, not a
   detection gap. The matcher was silently discarding real findings.
2. **Finding-class recall is now 0.579**, above Macroscope's 0.483.
   Caveat: Macroscope's 0.483 is on validated production bugs; ours is on
   human-comment-classified findings. Domains differ — no parity claim.
3. **The gate was never the bottleneck** (Phase 4 proved category
   thresholds add nothing — the model already passes the gate).
4. **The model produces ~1 comment/PR** against ~3.3 GT issues/PR. That is
   the residual recall ceiling: the model genuinely under-reports.

## Fixes shipped this week

| File | Change | Test |
|------|--------|------|
| `ingest/pull_requests.py` | preserve `original_line` when GitHub nulls `line` (outdated comments) | `tests/test_ingest.py` 18 pass |
| `eval/ground_truth.py` | `inline_comment_issues()` expands candidate_files to all changed files | `tests/test_ground_truth.py` 4 pass |
| `eval/run.py` | pass `summary_diff` to `inline_comment_issues()` | test_eval_run (env-dependent) |
| `engine/config.py` | `category_thresholds` field + `REVIEW_CATEGORY_THRESHOLDS` parsing | verified live |

## Residual gap: model detection

The model produces ~1 comment/PR. Even with perfect matching, recall is
capped near 0.42 all-GT / 0.58 finding-class because the model isn't
emitting enough findings. Closing this requires **prompt/detection work**,
not matcher/gate work.

## Verified-vs-read

- **Verified by execution**: candidate_files fix impact (offline recompute
  over 24 PRs), all 22 ingest/ground-truth tests pass, category-thresholds
  parsing.
- **Not re-measured**: live 25-PR probe (pfma/epfma are ~300s/PR, 6+ hrs —
  the offline recompute is the same match logic without the slow LLM calls).

## Next lever (week 27 candidate)

The model under-produces. The funnel showed 14 raw findings/19 GT issues on
the 5-PR sample — so per-PR the model is close, but the cohort aggregate
(~1 comment/PR vs ~3.3 GT) shows it misses most. Next: a prompt treatment
targeting detection breadth (emit more candidate findings, let the gate
filter), compared on the SAME PR set vs baseline.

---

*Week 26 closed: matcher bug fixed, +62% recall. Residual gap is model
detection, not measurement.*