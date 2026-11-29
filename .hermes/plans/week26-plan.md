# Week 26 Plan: Verify Metric Comparability, Then Improve True Detection

> Replaces the superseded week25 strategy of treating fragment exclusion
> as proof that Review-Agent is already near Macroscope. The metric
> definition itself must be verified before any parity claim.

## Week 25 outcomes and evidence

- The independent funnel probe reproduced **14 raw → 13 line-valid → 8
  gated → 5 matched / 19 all-GT** (all-issue recall 0.263, precision
  0.625) on 5 PRs. This is a small diagnostic sample, not a cohort result.
- A live GitHub response proved outdated line comments may have
  `line: null`, `original_line: 235`; the ingest previously coerced null to
  `0`. The ingest now retains `line` or falls back to `original_line`.
- **15/19** GT entries in the 5-PR manifest had `line: 0` or `None`, but
  correcting anchors is a data-integrity fix, not a demonstrated recall
  lever: on the funnel sample the limiting unmatched cases include file
  mismatches. Do not report an anchor-only recall gain.
- The repo classifier labels **20/82 (24.4%)** of the week19 manifest as
  finding-class. A reviewer independently found a phrase-list estimate of
  23.2% did not reproduce (their recompute: 27/82); use only the canonical
  classifier, and preserve both all-GT and finding-class metrics.
- Week24 cat-thresh is **5 successful PR rows**; its `finding_gt` is 4 and
  v11 matched-finding is 2 (0.50), a very small sample. The `category_thresholds`
  Settings field is currently an uncommitted change; week24 results are not
  evidence that a clean checkout has this feature wired.
- Current compacted data shows the probe range is high variance: week22
  baseline 13 PRs = 7/42 all-GT (0.167), frontier 5 PRs = 3/4
  finding-class (0.75), week25 cohort only 4 complete PRs = 2/40
  (0.05). No 50-PR cohort completed.

## Precondition: establish Macroscope metric semantics

The cited Macroscope 48.31% is not yet shown to use the same GT unit,
matching rule, or category denominator as Review-Agent. Before comparing:

1. Locate the primary source for 48.31% (report/table/code), record its
   numerator, denominator, item definition, cohort size, and matching
   method. Do not infer from secondary plan prose.
2. Map those definitions to our `gt_composition.classify` categories and
   `eval.match` behavior. If the denominator/category cannot be established,
   report parity as **not comparable**, not as met or missed.
3. Publish paired numbers on our cohort: all-GT recall, finding-class
   recall, precision, comments/PR, and uncertainty/sample size. A filtered
   denominator is descriptive until Macroscope's is confirmed.

## Ranked work (expected gain / cost / speed / risk)

| Rank | Approach | Expected effect | Cost | Latency | Evidence / risk |
|------|----------|-----------------|------|---------|-----------------|
| A | **Resolve Macroscope's metric definition; dual-score cohort** | prevents false gap claims | $0 | none | prerequisite; low implementation risk |
| A | **Complete the `original_line` ingest fix + regression test** | corrects GT anchors; gain unproven | $0 | none | live API shape verified; low |
| A | **Unmatched-case taxonomy: file/token/line/payload miss** | identifies high-yield fix | $0 | one cache/probe analysis | small sample, no code until root cause |
| B | **Category-threshold comparison on fixed 25-PR cohort** | prior 0.50 finding recall is only n=4 | same-model calls | same | medium; gate precision and cost |
| B | **Prompt treatment targeting file-level consequences** | possible true recall gain for file-mismatch misses | same-model calls | low/medium | hypothesis only; test treatment vs baseline on same PR set |
| C | **Expert few-shot/CoT** | unknown | ≥1.5× tokens | +30% | only after simpler treatment; prior pfma few-shot regressed |
| Dropped | Frontier model swap, ensemble, expert agreement ≥2 | no proven net lift / recall loss | 2–10× / 3× | high | prior small probes; do not revisit absent new evidence |

## Phase 1: Finish GT anchor correctness (day 1)

- [x] RED test: null live line + `original_line=235` previously yielded 0.
- [x] Fix ingest to preserve a real anchor; existing `ground_truth.py`
      correctly maps a missing line to `None`.
- [x] Verify RED/GREEN, mutation, and live API behavior.
- [x] Add a no-anchor case (`line=null`, `original_line=null`) asserting
      `None`; focused ingest/ground-truth tests pass (18 passed).
- [x] No persisted cohort artifacts were overwritten; fix is at ingest, raw
      probe artifacts remain untouched.

## Phase 2: Metric-definition audit + cohort reconstruction (day 1-2)

- [ ] Find and cite primary Macroscope metric source; record numerator,
      denominator, cohort, unit, and matching semantics.
- [ ] Build a fresh 25-PR manifest from the exact prior PR set, retaining
      original GT comments, raw line/original_line, file, diff hunk, and
      canonical finding-class label. Never edit old result artifacts.
- [ ] Score old completed engine outputs against both denominator views
      where raw data permits; otherwise rerun only the missing PRs under
      the cheaper non-frontier config. Include status/coverage counts.
- [ ] Gate: no parity statement unless metric unit and denominator match;
      all-issue and classifier-restricted scores both reported.

## Phase 3: Diagnose the 3/8 output-to-GT gap (day 2)

- [ ] For every gated unmatched output and each unmatched GT issue, compute
      why `comment_matches_issue` returns false: file, token overlap, anchor.
- [ ] Check the exact PR payload and changed files for each file-mismatch
      candidate. Distinguish a genuine sibling-file defect that the engine
      missed from a GT scope/attribution ambiguity.
- [ ] Human-adjudicate ambiguous pairs blind to the model configuration.
- [ ] Gate: cause table with evidence for every miss; no matcher relaxation
      based on desired recall.

## Phase 4: Run one controlled low-cost treatment (day 3-4)

- [ ] Choose the treatment from Phase 3 findings. First candidate: prompt
      explicitly trace changed-file interactions and ask whether a changed
      file's behavior breaks code in another changed file; do not widen
      candidate paths or line tolerance.
- [ ] Compare baseline vs treatment on the **same 25 PRs**, same model,
      max rate, prompt context, parser, gate and GT version. Cache keys must
      differ only by prompt-version/treatment.
- [ ] Report matched TP, comments, FP, all-GT and finding-class recall,
      precision, cost and latency per PR plus aggregate.
- [ ] Gate: accept only if recall increases by ≥0.05 absolute with precision
      ≥0.40, no regression in security/correctness finding-class recall,
      and spend/latency remain within budget. Otherwise revert treatment.

## Phase 5: Cohort validation (day 5+)

- [ ] Run the best verified config on 50 PRs from the same cohort source;
      extend to 100 only if variance is too high.
- [ ] Include completed/error PR counts and uncertainty; do not treat
      incomplete runs as zero findings.
- [ ] Blind adjudication on mismatches, independently sampled.
- [ ] Compare to Macroscope only if Phase 2 establishes comparable metrics.
      Otherwise state the numeric gap is unresolved and name the missing
      source/definition.

## Success gates

| Metric | Current evidence | Week26 minimum | Target |
|--------|------------------|----------------|--------|
| Comparable detection vs Macroscope | **Unknown** | source definition verified | no claim before verification |
| All-GT recall | 0.11–0.26 on small, different probes | report with coverage | improve ≥0.05 absolute on paired PRs |
| Finding-class recall | 0.50 on n=4 in week24 | 25 PRs, canonical labels | ≥0.55 if comparable |
| Precision | 0.50–0.75 on small probes | ≥0.40 | ≥0.55 |
| Cost / 100 PRs | not re-measured | measure | <$0.50 |
| Latency / PR | ~165s in week24 logs | measure | <200s |

## Risks

- **Metric gaming by excluding GT categories:** always report all-GT beside
  finding-class; no denominator change silently replaces prior values.
- **Matcher inflation:** keep path scope and tolerance unchanged; adjudicate
  disagreement rather than relaxing match rules.
- **Small cohort variance:** same-PR paired tests, then 50-PR validation.
- **Model cost creep:** keep the cheaper route and existing cap; no frontier
  calls unless a later paired test justifies the price.
- **Inherited failures:** bind test output to current tree and distinguish
  failures caused by current dirty config/routes from this ingest change.

## Review round 1 dispositions

Four plan defects were independently found and accepted: the 23.2% fragment
share was unreproducible; anchor correction could not satisfy the proposed
5→7 recall gate; week24 cat-thresh rows were successful, not errors; and
unmatched GT examples failed on file mismatch, not line. Full evidence is in
`.hermes/plans/week25-plan.md`.

---

*State: GT anchor correction is implemented and tested; metric comparability
with Macroscope is not yet established. No claim of closing the gap.*
