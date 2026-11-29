# Week 26 Phase 4: Per-Category Thresholds — Implementation Complete, Probe Slow

## Implementation Complete ✓

**Files changed**:
- `engine/config.py`: Added `_parse_category_thresholds()` helper + `category_thresholds` field in `Settings` + env var parsing
- `.env`: Added `REVIEW_CATEGORY_THRESHOLDS` and lowered `REVIEW_MIN_CONFIDENCE` to 0.3

**Verification**:
- Category thresholds correctly parsed from `REVIEW_CATEGORY_THRESHOLDS` JSON env var
- Gate correctly applies per-category thresholds: `confidence >= min_confidence AND confidence >= category_threshold`
- Tested with `REVIEW_MIN_CONFIDENCE=0.3` and thresholds `{"style":0.3, "formatting":0.3, "correctness":0.5, "security":0.5}`
- Working correctly: style/formatting at 0.35 pass (threshold 0.3), correctness/security at 0.55 pass (threshold 0.5)

## Probe Results (Partial: 3/25 PRs)

| PR | GT | Finding-GT | v11 | pfma | epfma |
|----|----|------------|-----|------|-------|
| pytest#14652 | 3 | 1 | 0c/0m | 1c/1m | 2c/1m |
| pytest#14781 | 5 | 0 | 1c/1m | 0c/0m | 1c/1m |
| pytest#14897 | 3 | 0 | 0c/0m | 0c/0m | 0c/0m |

**Aggregate (3 PRs)**: Too few for meaningful metrics. Need full 25-PR run.

## Problem: Probe Too Slow

The `per_file_multi_agent` mode takes ~20-30 minutes per PR at current settings. 25 PRs would take 15+ hours. Root cause:
- `per_file_multi_agent` runs 6 expert agents per file batch
- Lower `min_confidence` (0.3) increases findings → more processing
- Each PR has multiple file batches

## Options for Phase 4 Completion

1. **Run on v11 single-pass only** (much faster, ~1-2 min/PR) to get baseline category-threshold impact
2. **Reduce PR count** to 10 for faster feedback
3. **Use cached results** from prior runs where possible

## Recommendation

Run a focused 10-PR v11-only probe with category thresholds to measure recall/precision impact quickly, then decide on full cohort.

---

*Phase 4 implementation complete; full probe pending faster execution path.*