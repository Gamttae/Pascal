# Week 25 Plan: Where Recall Actually Dies (funnel-diagnosed)

> Created 2026-11-22. Revised after an independent review round (1 round,
> `passed: false`, 4 findings — all incorporated; see "Review round 1").
> Supersedes the approach ranking in week24-plan.md, which was written
> before the funnel diagnosis.

## What the funnel diagnosis showed

`scripts/diag_funnel.py` runs the real v11 pipeline and counts findings at
every stage. On the 5-PR sample (week19 manifest, pytest), reproduced
exactly by the independent reviewer:

```
#14652: raw=3 parsed=3 lined=2 gated=1 matched=1 gt=3
#14781: raw=2 parsed=2 lined=2 gated=1 matched=1 gt=5
#14897: raw=1 parsed=1 lined=1 gated=0 matched=0 gt=3
#14742: raw=6 parsed=6 lined=6 gated=4 matched=2 gt=4
#14910: raw=2 parsed=2 lined=2 gated=2 matched=1 gt=4
TOTAL raw=14 parsed=14 lined=13 gated=8 matched=5/19
recall=0.263 precision=0.625
rejected: {line_not_added: 1}
```

Three claims hold by execution:

- **The model is not the bottleneck.** It emitted **14 findings for 19 GT
  issues** (0.74 per issue). Every plan since week 19 assumed we
  under-report; on this sample we do not.
- **The gate is not the bottleneck.** 14 raw → 13 lined → 8 gated; only
  **1** rejected on line anchoring.
- **Matching is where findings die.** 8 gated → 5 matched.

## What the review round overturned

The first draft of this plan argued the gap was a "wrong-denominator
artifact" and that Phase 2 (anchor fix) would restore earned recall. The
reviewer falsified both. This plan now says only what the evidence supports:

1. **The fragment share does not reproduce.** The draft claimed 23.2%
   (19/82) using a reply/ack phrase list; the reviewer's independent
   recompute with the same method gives **27/82 = 32.9%**, and the repo's
   own `scripts/gt_composition.py` classifies **75.6%** of issues as
   non-finding. The draft's exact figure is not reproducible by its stated
   method, so no argument may rest on it.
2. **Anchor correction cannot raise recall on this sample.** The GT anchor
   lines here are already the defect anchors (`1229`) or an unset sentinel
   (`0`/`None`) — **not** reply lines. Correcting an anchor can only narrow
   what matches, never widen it. Even with oracle-corrected anchors
   hand-set to each comment's real line, matched goes **5 → 6, not 5 → 7**.
   The draft's Phase 2 gate was unachievable as written.
3. **`category_thresholds` was misdiagnosed.** The field is *uncommitted*
   (absent at HEAD `c1b03f8`), and `week24-probe-cat-thresh.jsonl` holds
   **5 `ok` rows with real results** — not error rows.
4. **Why the unmatched GT really fail: file, not line.** `#14781`'s lc0–lc3
   anchor to `src/_pytest/_code/code.py`, while the only finding that PR
   produced is in `testing/code/test_excinfo.py`. `match.py:51-52` requires
   `comment.path in issue.candidate_files` and returns False immediately
   when the paths differ. No anchor tolerance can cross a file boundary.

## The real anchor defect (verified live, still worth fixing)

Separately from the recall argument above, the GT pipeline **does** destroy
a real anchor. Confirmed against the live API:

```
$ gh api repos/pytest-dev/pytest/pulls/14910/comments \
    --jq '.[0] | {path, line, original_line}'
{"path":"testing/test_monkeypatch.py","line":null,"original_line":235}
```

`ingest/pull_requests.py:285` does `"line": c.get("line") or 0`. GitHub
returns `line: null` for any comment made against a since-moved commit and
puts the real anchor in `original_line`, which the ingest never reads. The
`or 0` then coerces the missing anchor to `0`.

Measured on the 5-PR sample: **11 of 19** GT issues have `line: 0`, 4 have
`line: None`, only 4 carry a real line. With `LINE_TOLERANCE = 50`, a
`line: 0` issue can only ever match a finding at lines 0–50.

This is a **correctness fix to the GT, not a recall lever.** It makes the
recorded anchor true; it does not by itself raise this sample's recall
(that miss is a file mismatch). Fix it because a wrong anchor silently
biases every line-based match, but do not sell it as closing the gap.

## Corrected baseline

| Metric | Value | Source |
|--------|-------|--------|
| GT recall (all issues) | 0.11–0.26 | probes |
| Precision | 0.50–0.75 | probes |
| Comments per GT issue | **0.74** | diag_funnel (verified) |
| Findings lost to the gate | **1/14** | diag_funnel (verified) |
| Findings lost to matching | **3/8** | diag_funnel (verified) |
| GT with a destroyed anchor (`line` 0/None) | **15/19** | this analysis |
| GT classified finding-class | 20/82 = **24.4%** | `gt_composition.classify` |
| GT classified non-finding | **75.6%** | `gt_composition.classify` |

## The gap question, stated honestly

There is no reproducible measurement showing we are "4.6× from
Macroscope." The 0.483 target is Macroscope's *detection* rate; our
denominator includes conversational fragments and bot overviews that no
reviewer comment can match, at whatever share the repo's classifier
actually reports (24.4% finding-class — not the 26.3% or 23.2% figures
quoted in prior plans).

**What we can defend today:**
- We produce 0.74 findings per GT issue (not under-reporting).
- We lose 3 of every 8 produced findings to matching.
- Finding-class GT is 24.4% of the denominator.

**Therefore the highest-value work is adopting a defensible denominator and
re-basing the comparison on it** — not tuning the prompt further against a
mix of fragments.

## Ranked approaches

| # | Approach | Expected effect | Cost | Speed | Risk | Rank |
|---|----------|-----------------|------|-------|------|------|
| 1 | **Adopt `gt_composition.classify` as the scoring denominator** (finding-class only), report both | makes recall comparable to Macroscope | $0 | instant | Low | **A** |
| 2 | **Fix the GT anchor loss** (`original_line`/`diff_hunk` in ingest) | correctness; unbiases line matches | $0 | instant | Low | **A** |
| 3 | **Investigate the 3/8 matching loss** — file-mismatch cases are a *finder* problem | +real recall | $0 (analysis) | instant | Med | **B** |
| 4 | **Per-category thresholds** (real wk24 result: finding-class 2/4 = 0.500) | +recall at the gate | $0 | instant | Low | **B** |
| 5 | Expert few-shot + CoT | +0.05 | 1.5× tokens | +30% | Med | **C** |
| 6 | Model swap to frontier | **0 (proven, wks 24/25)** | 2–10× | same | — | **DROPPED** |
| 7 | Ensemble / expert agreement | **0, −recall (proven)** | 3× | 3× | — | **DROPPED** |

### Why approach 1 first
It is the only change that makes our number mean what Macroscope's means, it
is a scoring change with zero engine risk, and every later week's numbers
become comparable. Report both denominators so it is never silent.

### Why approach 3 second
3 of 8 produced findings go uncredited. The reviewer showed at least one
case is a **file mismatch** — the model found a real issue in
`testing/code/test_excinfo.py` while the human commented on
`src/_pytest/_code/code.py`. That is not a matcher bug to patch; it is
evidence the *finder* misses sibling-file consequences of the same defect.
That is a genuine recall lever, and free to investigate.

## Phases

### Phase 1: Fix the GT anchor (day 1)
- [x] `ingest/pull_requests.py` — preserve `line`, fall back to
      `original_line`, and retain `None` instead of coercing to `0`.
- [x] `tests/test_ingest.py` — RED/GREEN test proves null `line` plus
      `original_line: 235` yields 235, and a live `line: 12` wins.
- [x] Focused proof: `tests/test_ingest.py` — 14 passed; live PR 14910's
      three comments now anchor at line 235 (previously 0).
- [x] Mutation check: reverting to `or 0` makes the regression fail.
- [ ] Add a no-anchor case asserting missing `line` and `original_line`
      remain `None`; then run the focused ingest/ground-truth tests.
- [ ] Gate: raw `line: null`, `original_line: 235` stays 235 after ingest; no
      cohort artifacts overwritten.

### Phase 2: Score against the finding-class denominator (day 1)
- [ ] Adopt `scripts/gt_composition.classify` in the probe/manifest path so
      every report carries **both** `gt` (all) and `finding_gt`.
- [ ] Re-derive weeks 22/24/25 results on both denominators; write the
      comparison table.
- [ ] Gate: the finding-class numbers reproduce the `finding_gt` column
      already present in the probe files (frozen baseline).

### Phase 3: Investigate the 3/8 matching loss (day 2)
- [ ] Enumerate every unmatched produced finding; classify each miss as
      file-mismatch / token-mismatch / line-mismatch.
- [ ] For file-mismatch cases, determine whether the model had the sibling
      file in its payload (finder gap vs payload gap).
- [ ] Gate: a written cause per case; no code change until the cause is known.

### Phase 4: Per-category thresholds at a real scale (day 2-3)
- [ ] Wire `REVIEW_CATEGORY_THRESHOLDS`; commit the `category_thresholds`
      field that `reviewer.py` already reads.
- [ ] 25-PR probe, both denominators.
- [ ] Gate: finding-class recall ≥ 0.40 with precision ≥ 0.40.

### Phase 5: Cohort + decision (day 4-5)
- [ ] 50-PR manifest with fixed anchors, both denominators.
- [ ] Blind adjudication on mismatches (week10-14 pattern).
- [ ] Decision gate vs Macroscope 0.483 **on the finding-class denominator**.

## Fixes shipped this week
- `scripts/diag_funnel.py` — new stage-funnel diagnostic (raw → parsed →
  lined → gated → matched). It is the instrument that located the real
  bottleneck; prior weeks inferred "the model finds nothing" from
  post-match counts alone.
- `engine/config.py` — restored `category_thresholds: dict | None = None`
  to `Settings`. `reviewer.py:96,393` and `gate.py:138` read it, and the
  week24 cat-thresh probe (11-19 05:32, 5 `ok` rows, finding-class 2/4)
  ran against a working-tree copy that had the field; it was never
  committed, so a clean checkout of that code path raised
  `AttributeError`. Committing it makes the week24 result reproducible
  from HEAD. (Corrected after review: this was a *latent* gap, not the
  cause of any recorded error row.)
- Reverted routes to the cheaper model group with the non-batch budgeted
  fallback (`z-ai/glm-5.3-flash`), max blended rate $0.31.

## Success metrics (week 25)

| Metric | Current | Minimum | Target | Macroscope |
|--------|---------|---------|--------|------------|
| Finding-class recall | 0.50 (2/4, wk24 v11) | 0.40 | 0.55 | **0.483** |
| GT recall (all issues) | 0.11–0.26 | report only | report only | — |
| Precision | 0.50–0.75 | 0.40 | 0.55 | — |
| GT anchor correctness | 15/19 destroyed | 0 destroyed | 0 | — |

Latency and cost are **not** re-measured this week; the week24 logs show
mean ~165s/PR, which the reviewer flagged as above the old plan's claimed
~100s. Treat the stale figure as retired and re-measure in Phase 4.

## Risk mitigation

| Risk | Mitigation |
|------|------------|
| Changing the denominator inflates the headline | Report BOTH numbers in every table; freeze the all-issues figure as the audit trail |
| Fragment classifier is itself unreproducible | Pin it in `gt_composition` tests; the reviewer's 32.9% ↔ 24.4% spread is the counter-evidence that a hand-rolled phrase list is not a metric |
| Anchor fix mistaken for a recall lever | Stated explicitly above: correctness fix; recall moves in Phase 3-4 |
| Small samples | Gate Phase 4-5 on 25/50 PRs |

## Review round 1 (independent, `passed: false`)

| # | Finding | Disposition |
|---|---------|-------------|
| 1 | Fragment share 19/82 unreproducible (reviewer: 32.9% by the same method; classifier: 75.6% non-finding) | **Accepted** — claim removed; classifier adopted as the metric |
| 2 | Phase 2 root cause false; "5→7" unachievable (oracle best = 6) | **Accepted** — anchor reframed as correctness, not recall |
| 3 | `category_thresholds` misdiagnosed; week24 rows are `ok` not errors | **Accepted** — "fixes shipped" corrected |
| 4 | Unmatched GT fail on file mismatch, not line | **Accepted** — became Phase 3, the real recall lever |

Not verified by the round: cost/latency metrics (stale, retired above);
live routing of the reverted route config.

---

*Baseline: finding-class recall 0.50 (wk24), all-issue recall 0.11–0.26,
precision 0.50–0.75 | Diagnosed bottleneck: matching + denominator,
not detection | Macroscope target: 0.483 finding-class*
