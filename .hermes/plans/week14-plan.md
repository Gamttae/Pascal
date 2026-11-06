# Week 14 Plan: Fix Repo Context Regression, Restore Precision

## Current State vs. Targets

| Metric | Week 12 (best) | Week 13 (regression) | Target (Macroscope GLM 5.3 Max) |
|--------|----------------|----------------------|----------------------------------|
| Blind precision | **67.7%** | 38.7% | 78.4% |
| Matched agreement | **45.5%** | 27.7% | 48.3% |
| Hedge rate | 12.9% | 51.6% | < 15% |
| Noise rate | 19.4% | 9.7% | < 15% |

## Root Cause: Repo Context Regression

Repo context (`REVIEW_REPO_CONTEXT=true`) introduced noise/confusion:
- Hedge rate exploded: 12.9% → **51.6%**
- Judges overwhelmed by extra context, defaulted to hedging
- Precision collapsed: 67.7% → 38.7% (below baseline 57.4%)
- Matched agreement dropped: 45.5% → 27.7%

## Ranked Approaches for Week 14

| # | Approach | Precision Δ | Cost | Speed | Effort | Risk |
|---|----------|-------------|------|-------|--------|------|
| **1** | **Disable repo context** (revert to Week 12 config) | +20-25pp | Same | Same | Low | Low - proven config |
| **2** | **Static analysis filter** (ruff/pyflakes/ESLint on cited files) | +5-8pp | +30% tokens | +20% | Low | Low |
| **3** | **Re-calibrate confidence thresholds** per repo | +3-5pp | Same | Same | Low | Low |
| **4** | **Evidence quality gate** (stricter evidence requirements) | +3-5pp | Same | Same | Low | Low |
| **5** | **Selective repo context** (only for high-confidence repos) | +3-5pp | +20% tokens | +15% | Medium | Medium |
| **6** | **Ensemble consensus** (2 judges, majority vote) | +5-8pp | 2x cost | 2x time | Medium | Medium |

## Week 14 Recommended: Combined Approach (1 + 2 + 3)

**Primary: Disable repo context** (revert to proven Week 12 config)
- Revert `REVIEW_REPO_CONTEXT=false`
- Restores proven 67.7% precision baseline

**Secondary: Add static analysis filter**
- Run ruff/pyflakes/ESLint on cited files before adjudication
- If linter contradicts claim → auto-noise
- Conservative: linter failure → hedge (not noise)
- Expected: +5-8pp precision, noise reduction

**Tertiary: Re-calibrate per-repo confidence thresholds**
- Use Week 12 data to set per-repo cutoffs
- High-confidence repos: lower threshold (0.45)
- Low-confidence repos: higher threshold (0.65)
- Fallback: global 0.55 for <10 samples

## Week 14 Actions

1. **Disable repo context** in config (`REVIEW_REPO_CONTEXT=false`)
2. **Implement static analysis filter** (ruff/pyflakes/ESLint)
3. **Re-calibrate thresholds** using Week 12 data
4. **Generate Week 14 worklists** with repo context disabled
5. **Prefetch sources** (already have scripts)
6. **Dispatch adjudication** with updated brief
7. **Validate and compare** against Week 12 baseline

## Success Criteria

| Metric | Minimum | Target | Stretch |
|--------|---------|--------|---------|
| Blind precision | ≥ 60% | ≥ 68% | ≥ 75% |
| Matched agreement | ≥ 35% | ≥ 45% | ≥ 50% |
| Hedge rate | ≤ 20% | ≤ 15% | ≤ 10% |
| Noise rate | ≤ 15% | ≤ 10% | ≤ 8% |

## Rollback

If precision < 50% or noise > 25%, revert to Week 12 config immediately.

---

**Next step:** Commit plan, run review, execute Week 14.