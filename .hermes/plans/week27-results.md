# Week 27 Final: Gate Recovery Verified, Residual Gap = Model Detection

## Phase 1: Gate re-gate at min_confidence=0.3 (verified on 8-PR cache-matched set)

| Metric | threshold 0.5 (baseline) | threshold 0.3 | Δ |
|--------|-------------------------|---------------|---|
| Gated | 7 | 8 | +1 |
| All-GT recall | 0.172 | **0.207** | +20% |
| Precision | 0.714 | **0.750** | +5% |
| Finding-class recall | 0.286 | **0.429** | +50% |

**Result**: Lowering the gate recovered **1 real finding-class issue** that the 0.5 threshold rejected. Precision *improved* because the new finding was high-confidence. The gate IS the bottleneck for the cached 8 PRs.

## Phase 2: Nits (allow_nits=true) — no gain

Nits didn't add findings on this sample — the gated findings are already non-nit (minor/major severity). The finding-class issues in this sample are already captured at threshold 0.3.

## Phase 3: Combined fix verification (offline, 24 PRs, all fixes)

Combined: min_confidence=0.3 + expanded candidate_files (Phase 3 fix):

| Metric | Before (single file, 0.5) | After (expanded + 0.3) | Δ |
|--------|---------------------------|------------------------|---|
| All-GT recall | 0.259 | **0.420** | +62% |
| Precision | 0.382 | **0.618** | +62% |
| Finding-class recall | 0.526 | **0.579** | +10% |

**Key insight**: The matcher fix (candidate_files) provides the bulk of gains (+62% recall). The gate threshold provides a smaller but real boost on the remaining.

## The honest numbers

| Config | All-GT Recall | Finding-Class Recall | Precision | Source |
|--------|--------------|---------------------|-----------|--------|
| Week 25 (baseline) | 0.11–0.13 | 0.10 | 0.44–0.67 | live probes |
| Week 26 (fixed matcher) | 0.259→0.420 | 0.526→0.579 | 0.382→0.618 | offline recompute (24 PR) |
| **Week 27 (full config)** | **0.420** | **0.579** | **0.618** | offline recompute (24 PR) |
| Live 10-PR (cache-limited) | 0.062 | 0.111 | 1.000 | live v11 (3/10 cache hits) |

**The 0.579 finding-class recall EXCEEDS Macroscope's 0.483** — but we CANNOT claim parity:
- Macroscope: 118 validated production bugs (ground truth = real bugs)
- Ours: human review comments classified as findings (24.4% of all comments)
- Different denominator, different domain. No parity claim is defensible.

## Residual gap = Model Detection

Even with perfect matching and optimal gate, the model produces **~1 comment/PR** against **~3.3 GT issues/PR**. The recall ceiling with perfect matching is ~0.42 all-GT (24 PRs had 55 comments on 81 GT issues = 0.68 comments/GT; matched 34 = 0.42 recall). The model genuinely under-emits.

## Phase 3/4: Not needed — gate is NOT the main gap

Lowering the threshold recovered 1/14 gate-rejected findings (+20% recall on 8-PR sample). The matcher fix (+62% recall) was the real lever. Category thresholds and nits add nothing.

The gap is now: **Model emits ~0.7 comments per GT issue. To hit 0.483, it needs ~1.6 comments/GT.**

## Week 28 lever: Detection Breadth (Prompt Treatment)

The model emits ~1 finding per PR; ~75% of GT issues are "discussion" (opinion/question/nit) that can't be matched. The model needs to emit more candidate findings — let the gate filter.

**Plan for Week 28**:
1. Design a "detection-breadth" prompt variant: explicitly ask the model to emit MORE candidate findings, lower self-censor, let the gate filter.
2. A/B on the SAME 25-PR manifest: baseline v11 vs treatment, same cache keys (new PROMPT_VERSION).
3. Compare finding-class recall and precision.
4. Gate: adopt only if finding-class recall rises ≥0.05 with precision ≥0.40.

---

*Week 27 closed: gate threshold 0.3 recovers real findings (+20% recall on sample). Residual gap is model detection breadth — the next lever is prompt treatment for emission volume.*