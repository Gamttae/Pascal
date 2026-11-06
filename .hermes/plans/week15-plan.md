# Week 15 Plan: Closing the Gap to Macroscope Benchmarks

## Current State vs. Macroscope Targets

| Metric | Week 14 | Macroscope GLM 5.3 Max | Gap |
|--------|---------|------------------------|-----|
| Blind precision | 71.0% (22/31) | 78.4% | -7.4pp |
| Recall (not measured) | — | 76.4% | Unknown |
| Detection rate (matched) | 50.5% | 48.31% | ✅ +2.2pp |
| Comments/PR (noise proxy) | 2.0 | 2.55 | ✅ |
| Cost/review | ~$0.0005 | $0.95 avg | ✅ 1,500x cheaper |

## Gap Analysis

**Primary gap: Precision (-7.4pp to GLM 5.3 max)**
- Current: 71.0% (22 TP, 3 hedge, 6 noise)
- Need: +7.4pp to reach 78.4%
- Current noise: 19.4% (6/31) - acceptable
- Current hedge: 9.7% (3/31) - convertible to TP with better evidence

**Secondary gap: Recall (unknown)**
- Macroscope: 76.4% recall on validated bugs
- We only measure precision on engine comments; recall on ground-truth bugs unknown
- Need recall measurement protocol

**Tertiary gap: Detection rate (-2.8pp to GLM 5.3 max tool)**
- Our matched agreement: 50.5% vs Macroscope 48.31% (tool-level)
- Actually ahead on this metric ✅

## Ranked Approaches for Week 15

| # | Approach | Precision Δ | Recall Δ | Cost | Effort | Notes |
|---|----------|-------------|----------|------|--------|-------|
| **1** | **Static analysis filter** (ruff/pyflakes/ESLint on cited files) | +5-8pp | +5-10pp | +30% tokens | Low | Highest ROI, easy to implement |
| **2** | **Repo-specific confidence calibration** | +3-5pp | +5-10pp | Same | Low | Builds on Week 12 data |
| **3** | **Evidence quality gate** (stricter evidence requirements) | +3-5pp | ↔ | Same | Low | Reject vague evidence |
| **4** | **Selective repo context** (only high-confidence repos) | +3-5pp | +5-8pp | +20% tokens | Medium | Re-enable context selectively |
| **5** | **Ensemble consensus** (2 judges, majority vote) | +5-8pp | +5-8pp | 2x cost | Medium | Better precision but costly |
| **6** | **Higher effort model** (max tokens, CoT) | +3-5pp | +5-10pp | 2-3x cost | Low | Switch from medium to max effort |

## Week 15 Recommended: Combined Approach (1 + 2 + 3)

**Primary: Static analysis filter (1)**
- Run ruff/pyflakes/ESLint on cited files before adjudication
- If linter reports issue contradicting claim → auto-noise
- Conservative: linter failure → hedge (not noise)
- Expected: +5-8pp precision, noise reduction

**Secondary: Repo-specific confidence calibration (2)**
- Use Week 12/14 data to set per-repo thresholds
- High-confidence repos: lower threshold (0.45)
- Low-confidence repos: higher threshold (0.65)
- Fallback: global 0.55 for <10 samples

**Tertiary: Evidence quality gate (3)**
- Reject evidence without file paths/line numbers
- Require actual quoted snippets (min 10 chars)
- Auto-flag generic phrases as insufficient

## Week 15 Actions

1. **Implement static analysis filter** (ruff/pyflakes/ESLint on cited files)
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
| Recall (measured) | ≥ 60% | ≥ 70% | ≥ 76.4% |

## Rollback

If precision drops below 60% or noise exceeds 25%, revert to Week 14 config.

---

**Next step:** Commit this plan, run /review, then execute Week 15.