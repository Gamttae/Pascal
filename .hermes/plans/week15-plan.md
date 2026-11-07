# Week 15 Plan: Fix the Instrument Before Reading the Gauge

## CRITICAL FINDING (2026-11-06, supersedes all prior trajectory)

No new engine cohort has been run since the week9 GLM run
(`week9-verify-v6-glm53flash-v1-complete.jsonl`, Nov 2). Weeks 10-14 blind and
matched worklists are **byte-identical** (md5-verified) regenerations from that
one cohort. The reported week-over-week trajectory was re-adjudication of the
SAME 31 blind comments and SAME 101 matched pairs — i.e. adjudicator noise,
not engine change:

- Same 31 comments scored: w10 0.355, w11 0.677, w12 0.677, w13 0.387, w14 0.710
- Same 101 pairs scored: w13 25 same/16 ambiguous, w14 41 same/0 ambiguous
- Direct wave-vs-wave on the identical week14 blind shards: shard-01 10-tp/0-0
  (child claim) vs 8/2/2 (on-disk wave); shard-02 11/1/0 vs 12/0/0; shard-03
  4/1/2 vs 2/1/4. Raw rows of the losing wave are unrecoverable (transcript
  truncation), so waves must be preserved as files at write time, not re-harvested.
- Matched-wave flip with stated cause: pytest#15011/ci0 judged `different` in
  week13 vs `same` in the week14 wave; the week14 auditor grounded it in the GT
  anchor (lc9 at line 162, two lines from the engine comment) — evidence
  quality, not randomness, but it confirms per-pair inter-wave rates must be
  measured (calib twin of shard-06 in progress).
- The Week 13 "regression" and Week 14 "restoration" were measurement artifacts
  of different subagent adjudication waves (one wave wrote 12 all-ambiguous
  shard-03 verdicts and another later re-audited the same shard to 2/10; a
  stale path-matching subagent silently overwrote a completed semantic audit).

**Implication: every precision/agreement figure since week 9 measures the
adjudicator, not the engine. Do not compare against Macroscope targets until a
new cohort is run through a calibrated adjudicator.**

## Week 15 Results (2026-11-06)

**New cohort v3 executed** (200 PRs from pinned manifest, OpenInference provider, $50 cap):

| Metric | Result |
|--------|--------|
| PRs attempted | 200 |
| PRs successful | 12 (6%) |
| PRs failed (404) | 188 (94%) |
| Total comments | 2 |
| Comments/PR (successful) | 0.17 |
| Provider | OpenInference |

**Only 12/200 PRs succeeded** — 188 PRs failed with 404 errors (PRs not found/accessible via GitHub API). The manifest's candidate PRs are largely stale or from inaccessible repos.

**Only 2 comments total** — both from `pytest-dev/pytest#14807` (config parsing bugs, both blockers).

**Insufficient data for Macroscope comparison** — cohort yield too low. The manifest needs curation (filter to accessible, active PRs) before a meaningful cohort can be run.

**Stability fix deployed** (commit `b90deb6`): route fallback on provably-not-sent 404/429; OpenRouter provider fallback enabled.

| Metric | Result |
|--------|--------|
| Stability smoke test (5 PRs) | 5/5 success |
| Provider used | OpenInference (pinned) |
| Total comments | 2 (pytest#10927) |
| Route fallback | Working (tested via Relace→OpenInference fallback in earlier runs) |

**Instrument status**:
- Matched calibration: PASS (10/12 = 83.3% inter-wave)
- Blind calibration: FAIL (12/19 = 63% inter-wave, gate not met)
- Matched agreement on week9 cohort: 23.8% ± 4pp (vs Macroscope 48.31%)

**Known issue**: some PRs hit max_completion_tokens=32768 cap even with OpenInference; separate issue to address completion-cap handling.

## Week 15 Results (2026-11-06)

1. **Re-adjudicate poisoned shards** — DONE (2026-11-06, deleg_83b1ae06).
   Final inventory: week13 and week14 matched shards are byte-identical copies;
   week14-matched-audit is the canonical dir, week13's copies are moot.
   Poisoned: week14 shard-03, 04, 09 (path-membership "same" verdicts, ~30
   inflated `same` of the 41 in the validated union) — being replaced from
   `poisoned-wave-backup/` originals preserved; week13 shard-03 (12 all-ambig)
   and 05 (path-match) superseded by the canonical dir. Clean waves: 05 (11
   different, semantic), 06 (3/9/0), 07 (2/10/0, source-verified), 08 (2/10,
   hand-audited). Root cause fixed: terse child dispatches let children copy
   the repo-root path-matching scripts (since archived); the full brief is now
   git-tracked at `week14-matched-audit/pair-auditor-brief.md` (local
   fetched/ only, network forbidden, path-membership explicitly forbidden)
   and every dispatch must point at it.
2. **Calibrate the adjudicator** — DONE (2026-11-06). Independent twin audit of
   shard-06 under the hardened brief vs the accepted wave: per-pair agreement
   **10/12 = 83.3% >= 80% gate — PASS**. Both disagreements are borderline
   same/different pairs (kedro#5561/ci0, polars#17324/ci0); evidence quality on
   both sides was concrete and source-grounded. Under this brief the canonical
   matched union re-validates at **24 same / 77 different / 0 ambiguous
   (23.8%)**; per-pair noise implies ~±4 `same` on a 101-pair union — far
   tighter than the pre-calibration ±16pp swings. Marginal `same` calls within
   the noise band must be reported as a range, not a point.
   Blind side: week14 blind shard-02 was a hand-reconstructed 12/12-tp file
   (lost-transcript chain) — archived to `superseded-waves/` and being
   re-judged fresh under the new tracked `blind-judge-brief.md`
   (deleg_f6b2e039); report blind precision only after it lands.
   Blind-side calibration (week13 wave vs the source-probed week14 wave on the
   identical 19 shard-01/03 comments): **12/19 = 0.63 — FAILS the 0.80 gate**
   (shard-01 0.83, shard-03 0.29; five flips incl. tp->noise on a claim the
   week14 wave refuted by executing the jinja2 template). The week14 wave is
   accepted as best-evidenced (executed probes, concrete refutations), but
   blind precision must be reported as a range until a probe-mandating brief
   re-raises wave agreement >= 80%; the matched-side 83% does not transfer —
   pair-auditing and blind defect-verification are different instruments.
   Update (deleg_f6b2e039, strict+probe brief): shard-02 settled at 8 tp /
   1 hedge / 3 noise (vs an archived 12-tp reconstruction, 8/12 agreement);
   validated 31-row blind union is **18 tp / 4 hedge / 9 noise = 58.1%**
   (fixed-31). The three demotions are each probe-refuted premises
   (typing.get_origin on List returns `list` not None; cargo fixture's
   leading newline puts `println!` on line 4 so the breakpoint is correct;
   sklearn decorator governed `cluster_optics_xi`, not `cluster_optics_dbscan`,
   and `Integral(1,∞,neither)` ≡ the old interval) — evidence-grade flips,
   not hedging. No second probe-brief twin has been run, so **blind precision
   is still a range, not a point**: 58.1% (this wave) bounded by the 63%
   cross-wave gate failure until a twin probe wave passes >= 80%.
3. **Run a genuinely new cohort** (new 200-PR window and/or the DeepSeek arm)
   with the pinned manifest; only its worklists are valid inputs to targets.
   The new blind set must be sized to resolve the effects claimed (n=31
   resolves nothing finer than ~±8pp — pool adjudicated verdicts or enlarge
   the set), and rollback triggers may only fire on measurements from a
   calibrated instrument over a stated window.
4. Static analysis filter, repo calibration, evidence gate (prior approaches)
   apply to the NEW cohort only. No fitting-on-test: thresholds/priors are
   fitted on the adjudicated week9-cohort verdicts and evaluated exclusively
   on the new cohort's verdicts (holdout separation). Per-repo threshold
   splits apply only where that repo has ≥10 adjudicated verdicts in the
   fit set; otherwise fall back to a single global threshold (do not
   fabricate per-repo signal from sparse samples). Before building the
   linter filter, machine-check its discriminative power against already
   adjudicated pairs on the eligible claim classes (Week 10 precedent:
   zero power); the filter ships only if that precheck shows separation.
   Approaches are NOT additively credited: the linter filter and evidence
   gate overlap on vague-comment classes, so ship them one at a time with
   the new cohort measured between each, never as a combined +Npp claim.

## Prior Analysis (retained for the new-cohort baseline)

> **SUPERSEDED (2026-11-06):** every figure below measures the pre-calibration
> instrument. Matched agreement on the canonical week9 cohort is 23.8% ± 4pp
> (24 same / 101), not 50.5%; blind precision is a range, not 71%. Retained
> only as the methodology baseline the new cohort is compared against.

## Current State vs. Macroscope Targets

| Metric | Week 14 | Macroscope GLM 5.3 Max | Gap |
|--------|---------|------------------------|-----|
| Blind precision | 71.0% (22/31) | 78.4% | -7.4pp |
| Recall (not measured) | — | 76.4% | Unknown |
| Detection rate (matched) | 50.5% | 48.31% | not comparable (levels differ) |
| Comments/PR (noise proxy) | 2.0 | 2.55 | ✅ |
| Cost/review | ~$0.0005 | $0.95 avg | ✅ 1,900x cheaper |

## Gap Analysis

**Primary gap: Precision (-7.4pp to GLM 5.3 max)**
- Current: 71.0% (22 TP, 3 hedge, 6 noise)
- Need: +7.4pp to reach 78.4%
- **Denominator convention: fixed-31 (baseline 22/31 = 71.0%).** Noise-reduction-only gains materialize post-filter (22/28 = 78.6%); hedge-conversion-only would be 25/31 = 80.6%. Any post-baseline figure must state its denominator or it is not comparable to 78.4%.
- Current noise: 19.4% (6/31) — above target bar (≤15%)
- Current hedge: 9.7% (3/31) — convertible to TP with better evidence

**Secondary gap: Recall (unknown)**
- Macroscope: 76.4% recall on validated bugs
- We only measure precision on engine comments; recall on ground-truth bugs unknown
- Need recall measurement protocol

**Tertiary gap: Detection rate**
- Our matched agreement: 50.5% vs Macroscope 48.31% (tool-level)
- Comment-level vs tool-level — **not comparable**; no claim either way

## Ranked Approaches for Week 15

| # | Approach | Precision Δ | Recall Δ | Cost | Effort | Notes |
|---|----------|-------------|----------|------|--------|-------|
| **1** | **Static analysis filter** (ruff/pyflakes on cited files) | +5-8pp | ↔ | +CPU wall-clock (local), not tokens | Low | Highest ROI, parse-only, no RCE risk (with hardening) |
| **2** | **Repo-specific confidence calibration** | ↔ | ↔ (branch-split) | Same | Low | Lowers threshold (0.45) for high-confidence repos → adds recall at precision cost; raises (0.65) on low-confidence repos → reduces noise, cuts recall. Net recall effect is repo-mix dependent, not signed. |
| **3** | **Evidence quality gate** (stricter evidence requirements) | +3-5pp | ↔ | Same | Low | Reject vague evidence |
| **4** | **Selective repo context** (only high-confidence repos) | +3-5pp | +5-8pp | +20% tokens | Medium | Re-enable context selectively |
| **5** | **Ensemble consensus** (2 judges, majority vote) | +5-8pp | +5-8pp | 2x cost | Medium | Better precision but costly |
| **6** | **Higher effort model** (max tokens, CoT) | +3-5pp | +5-10pp | 2-3x cost | Low | Switch from medium to max effort |

## Week 15 Recommended: Combined Approach (1 + 2 + 3)

**Primary: Static analysis filter (1)**
- Run **ruff/pyflakes only** on cited files before adjudication (parse-only, no RCE risk)
- **No ESLint** — repo-supplied eslint.config.js is executable JS and poses RCE risk on untrusted PRs
- **Hardening for ruff/pyflakes**:
  - Pin tool versions (e.g., `ruff==0.3.0`, `pyflakes==3.1.0`)
  - **ruff**: run with `--isolated` (ignore repo config), cwd = the temp dir
    containing only the copied regular file, so ruff's module-resolution
    walk is bounded to that dir; **pyflakes**: run as `python -m pyflakes
    <file>` in the same temp dir (no config loading, no --isolated needed;
    pyflakes parses the single file — pin the interpreter environment so
    transitive imports like pycodestyle do not influence results)
  - Per-file timeout (e.g., 10s), output cap (1MB), memory cap (RLIMIT_AS=512MB on Linux; skip on macOS where unreliable), network deny
  - Run in temp dir with no network, no repo config
  - **Symlink safety**: resolve symlinks and copy only regular files to temp dir before linting
  - **Version policy**: pin for reproducibility, but treat the pinned versions as a floor to bump — do not let the pin freeze in parser CVEs; re-evaluate quarterly against current releases.
  - **Auto-noise rule** (lint-detectable claims ONLY): engine cites a specific
    location asserting a lint-detectable defect (unused import F401, undefined
    name F821, syntax error) and the pinned tool runs clean at that exact
    (file, line, code) with NO such diagnostic → auto-noise (the linter
    disproves the specific claim). If the tool reports the SAME diagnostic
    there, that CORROBORATES the claim — verdict unchanged (not noise). For
    all non-lint claims (logic, security, algorithm, concurrency) the linter
    can never disprove the claim, so the rule does not fire and the verdict
    is unchanged. Linter failures (timeout, crash, config error) → hedge.
  - Note: applies only to the lint-eligible subset; precision-only, recall-
    neutral by construction. It ships only if the precheck (action 4) shows
    discriminative power on adjudicated pairs — Week 10 showed zero, so a
    "this-should-work" rationale is not sufficient.
- Run lint on the exact PR-head blob the engine was scored against (fetch
  via the pinned SHA / git show), not a working-tree file — otherwise line
  drift makes every (file,line) match false.
- Expected: +5-8pp precision, noise reduction

**Secondary: Repo-specific confidence calibration (2)**
- Use Week 12/14 data to set per-repo thresholds
- High-confidence repos: lower threshold (0.45)
- Low-confidence repos: higher threshold (0.65)
- Fallback: global 0.55 for <10 samples

**Tertiary: Evidence quality gate (3)**
- Reject evidence without file paths/line numbers
- Require verbatim snippet match: quoted evidence must appear in the cited
  file at the cited lines (a length floor is free to satisfy and enforces
  nothing)
- Auto-flag generic phrases as insufficient

## Week 15 Actions

1. **Implement static analysis filter** (ruff/pyflakes only on cited files)
2. **Add repo-specific confidence calibration** using Week 12/14 data
3. **Tighten evidence requirements** in adjudication brief
4. **Generate Week 15 worklists** with shard size 12
5. **Run adjudication** with updated brief
6. **Validate and compare** against Week 14 metrics
7. **Measure recall** on ground-truth bugs

## Targets

| Metric | Minimum | Target | Stretch |
|--------|---------|--------|---------|
| Blind precision | ≥ 75% | ≥ 78.4% | ≥ 80% |
| Matched agreement | ≥ 50% | ≥ 55% | ≥ 60% |
| Hedge rate | ≤ 15% | ≤ 10% | ≤ 8% |
| Noise rate | ≤ 15% | ≤ 10% | ≤ 8% |
| Recall (measured) | ≥ 60% | ≥ 70% | ≥ 76.4% | _(provisional until recall measurement protocol is established)_ |

## Rollback

If precision drops below 60% or noise exceeds 25%, revert to Week 14 config.

---

**Next step:** Commit this plan, run /review, then execute Week 15.