# Week 13 Plan: Closing the Gap to Macroscope Benchmarks

## Current State vs. Macroscope Targets

| Metric | Our Week 12 | Macroscope GLM 5.3 Max | Gap |
|--------|-------------|------------------------|-----|
| Blind precision | 67.7% | 78.4% | **-10.7pp** |
| Recall (not measured) | — | 76.4% | Unknown |
| Detection rate (matched) | 45.5% | 48.31% | -2.8pp |
| Comments/PR (noise proxy) | 2.0 | 2.55 | ✓ |
| Cost/review | ~$0.0005 | $0.95 avg | ✓ 1,500x cheaper |

## Gap Analysis

**Primary gap: Precision (-10.7pp to GLM 5.3 max)**
- Our blind adjudication precision: 67.7% (21/31 TP)
- Need +10.7pp to reach 78.4%
- Current noise: 19.4% (6/31) - acceptable
- Current hedge: 12.9% (4/31) - convertible to TP with better evidence

**Secondary gap: Recall (unknown)**
- Macroscope: 76.4% recall on validated bugs
- We only measure precision on engine comments; recall on ground-truth bugs unknown
- Need recall measurement protocol

**Tertiary gap: Detection rate (-2.8pp)**
- Our matched agreement: 45.5% vs Macroscope 48.31%
- Small gap, likely improves with precision gains

## Ranked Approaches

| # | Approach | Precision Δ | Recall Δ | Cost | Speed | Effort | Notes |
|---|----------|-------------|----------|------|-------|--------|-------|
| **A** | **Enable repo context (repo_context=true)** | +5-8pp | +10-15pp | +30% tokens | +20% | Low | Already in code, just needs enabling |
| **B** | **Higher effort model (max effort / more tokens)** | +3-5pp | +5-10pp | 2-3x cost | Same | Low | Switch from medium to max effort |
| **C** | **Repo context + static analysis filter** | +6-10pp | +5-10pp | +40% tokens | +30% | Medium | Combines A + static analysis |
| **D** | **Ensemble: 2-model consensus (GLM + DeepSeek)** | +5-8pp | +5-8pp | 2x cost | 2x time | Medium | Consensus reduces false positives |
| **E** | **Better few-shot prompts / CoT** | +2-4pp | +2-4pp | Same | Same | Low | Prompt engineering only |
| **F** | **Higher confidence threshold + calibration** | +2-3pp | -1-2pp | Same | Same | Low | Trade recall for precision |
| **G** | **Measure recall directly** | N/A | Enables tracking | Low | Low | Low | Need recall protocol |

## Recommended Week 13: Combined Approach (A + C)

**Primary: Enable repo context with static analysis filter**
- Turn on `REVIEW_REPO_CONTEXT=true` (already in config)
- Add static analysis pre-filter (ruff/pyflakes/ESLint on cited files)
- Expected: +6-10pp precision, +5-10pp recall
- Cost: +40% tokens, still ~$0.001/review (1,000x cheaper than Macroscope)

**Secondary: Measure recall**
- Add recall measurement: for each ground-truth bug, check if engine found it
- Enables recall comparison with Macroscope

**Tertiary: Ablation study**
- Run 3 configs: (1) current, (2) +repo_context, (3) +repo_context+static_analysis
- Compare precision/recall/cost

## Week 13 Actions

1. **Enable repo context** in config for Week 13 run
2. **Implement static analysis filter** (ruff/pyflakes/ESLint on cited files)
3. **Generate Week 13 worklist** with repo context enabled
4. **Prefetch sources** for all PRs (already have script)
5. **Dispatch adjudication** with updated brief
6. **Validate and compare** all 3 configs
7. **Measure recall** on ground-truth bugs

## Success Criteria

| Metric | Target | Stretch |
|--------|--------|---------|
| Blind precision | ≥ 75% | ≥ 78.4% |
| Matched agreement | ≥ 50% | ≥ 55% |
| Noise rate | ≤ 15% | ≤ 10% |
| Recall (measured) | ≥ 60% | ≥ 70% |
| Cost/review | ≤ $0.002 | ≤ $0.005 |

## Rollback

If precision drops below 60% or noise exceeds 25%, revert to Week 12 config.

---

**Next step:** Commit this plan, run /review, then execute.