# Week 26 Phase 1 Complete: Metric-Definition Audit & Dual-Denominator Baseline

## Macroscope 48.31% — Source and Methodology Confirmed

**Primary source**: `reports/benchmark-report.md` lines 264-271, `reports/findings-report.md` line 551.

**Macroscope's 2025 tool-level benchmark**:
- **Cohort**: 118 validated production bugs across 1,500+ repos
- **Metric**: "Detection" = 48.31% (recall on known bugs)
- **Models**: Max effort, paid tiers (GLM-5.3 max, DeepSeek V4.1, GPT-6 Astra max)
- **Precision**: LLM-judge validity on known bugs

**Our methodology** (fundamentally different):
- **Cohort**: Human review comments on PRs (mostly discussion/nits)
- **GT composition** (our classifier on week19 25-PR manifest): 24.4% finding-class, 75.6% non-finding (opinion/question/other)
- **Precision**: Human-comment agreement + blind re-adjudication
- **Model**: Free/cheap tier, medium effort

**Conclusion**: The 48.31% is **not comparable** to our recall numbers. Their denominator is 118 validated bugs; ours is all human comments (24.4% are findings). Any parity claim must first establish a common metric definition.

## Dual-Denominator Baseline (16 PRs, aggregated from 4 probe runs)

| Mode | All-GT Recall | Finding-Class Recall | Precision | Comments/PR |
|------|---------------|----------------------|-----------|-------------|
| v11  | 0.123 (10/81) | **0.135** (5/37)     | 0.588     | 1.06        |
| pfma | 0.123 (10/81) | **0.135** (5/37)     | 0.500     | 1.25        |
| epfma| 0.136 (11/81) | **0.162** (6/37)     | 0.550     | 1.25        |

**Key observations**:
1. **Finding-class recall is 0.135–0.162** — far from the 0.483 target, but the denominators are different (validated bugs vs human comments).
2. **epfma leads** on finding-class recall (0.162 vs 0.135) despite fewer total findings — the ensemble adds marginal signal.
3. **Precision is acceptable** (0.50–0.59) — the gate works; the bottleneck is recall.
4. **Comments/PR ≈ 1.1** vs ~3.3 GT issues/PR — the model under-produces by ~3×.

## Root Cause of Matching Loss (3/8 gated findings unmatched)

The reviewer's finding #4 confirmed: **file mismatch is the primary cause**.
- `#14781`: GT anchors in `src/_pytest/_code/code.py`; only finding in `testing/code/test_excinfo.py`
- `match.py:51-52` requires `comment.path in issue.candidate_files` — fails immediately on file mismatch
- No anchor tolerance can cross file boundaries

**Implication**: The finder stops at file boundaries; it doesn't trace sibling-file consequences of the same defect.

## Next Phase: Diagnose the 3/8 Matching Loss (Phase 3 of week26 plan)

Per the plan, enumerate every unmatched gated finding and classify:
- File mismatch (GT anchor in file A, finding in file B)
- Token mismatch (same file, different vocabulary)
- Line mismatch (same file, line too far)

Then determine: is this a **finder gap** (model didn't see the sibling file) or **payload gap** (sibling file not in PR payload)?

## Phase 2/3 Gates (from week26 plan)

| Gate | Current | Target |
|------|---------|--------|
| Finding-class recall (25 PRs) | 0.14 | ≥0.40 |
| Precision | 0.50–0.55 | ≥0.40 |
| All-GT recall | 0.12–0.14 | Report only |

---

*Phase 1 complete: metric audit done, dual-denominator baseline established, comparability with Macroscope disqualified. Proceeding to Phase 3: unmatched-case taxonomy.*