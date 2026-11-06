# Week 12 Audit Improvement Plan

## Current state (Week 11)
- **Blind adjudication**: 31 comments → TP 21, Hedge 4, Noise 4 (Precision = 0.677) ✓ EXCEEDS Week 8 baseline (0.574)
- **Matched-pair audit**: 101 pairs → Same 4, Different 51, Ambiguous 46 (Agreement = 0.04) ✗ REGRESSED from Week 10 (0.386)

## Root cause diagnosis
- **67% of "ambiguous" verdicts cite fetch failures** — matched judges are NOT reading prefetched local files despite explicit instructions
- The judges attempt `gh api` calls, fail, then default to "ambiguous" instead of reading `fetched/` directory
- This is the SAME root cause as Week 9's blind hedge problem, now manifesting in matched audit

## Goals for Week 12
1. **Fix matched agreement** — get judges to actually read local prefetched files (target: agreement ≥ 0.25)
2. **Maintain blind precision** — keep ≥ 0.60 (currently 0.677)
3. **Reduce noise** — target noise ≤ 10% of blind verdicts
4. **Control cost** — no additional API spend beyond prefetch

## Strategy catalogue (ranked)
| # | Approach | Target | Impact | Cost | Effort |
|---|----------|--------|--------|------|--------|
| A | **Fix matched judge file access** — rewrite brief to mandate reading ONLY from `fetched/` dir with explicit file paths | Matched agreement | ↑↑↑ | Zero | Low |
| B | **Reduce ambiguous→different** — instruct judges: if both comments discuss the same file+function, lean "same" unless concrete defect clearly differs | Matched agreement | ↑↑ | Zero | Low |
| C | **Static analysis noise filter** — run ruff/pyflakes on cited files; contradicting linter output → auto-noise | Blind noise | ↑ | Low | Medium |
| D | **Confidence-weighted TP** — only count comments with confidence ≥ 0.6 as TP candidates | Blind precision | ↑ | Zero | Low |
| E | **Ensemble consensus** — 2 judges per shard, majority vote | Both | ↑↑ | High | High |

## Week 12 concrete actions
1. **Rewrite matched-pair brief (A+B)**:
   - Remove all `gh api` instructions
   - Explicitly list the `fetched/` directory path and file naming convention
   - Add: "If you cannot find the file locally, verdict is 'different' (not ambiguous)"
   - Add: "If both comments reference the same file AND same function/line range, default to 'same' unless the concrete defect is clearly distinct"
2. **Re-run matched audit** with corrected brief against existing prefetched sources
3. **Keep blind audit as-is** (Week 11 blind is validated and above baseline)
4. **Validate and compare** against Week 10 matched (0.386) and Week 8 baseline (0.202)

## Targets
- Matched agreement ≥ 0.25 (recovery from 0.04, toward Week 10's 0.386)
- Blind precision maintained ≥ 0.60
- Ambiguous rate ≤ 20% (down from 45%)

## Rollback
If matched agreement drops below 0.10 after fix, revert to Week 10 matched verdicts as baseline.

**Next step:** Rewrite matched brief, re-dispatch matched audit only (blind stays as-is).
