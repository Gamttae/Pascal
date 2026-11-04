# Week 11 Audit Improvement Plan (GLM v6)

## Current state (Week 10)
- **Blind adjudication**: 31 comments → TP 17, Hedge 1, Noise 13 (Precision ≈ 54.8%)
- **Matched-pair audit**: 101 pairs → Same 39, Different 34, Ambiguous 28 (Agreement ≈ 38.6%)
- **Trend**: Fixed judge fetch failures with deterministic prefetch; precision near Week 8 baseline (54.8% vs 57.4%), matched agreement improved significantly (+18.4pp). Noise remains high (41.9%).

## Goals for Week 11
1. **Exceed Week 8 blind precision** (target ≥ 60%)
2. **Reduce noise** – cut noise rate below 30%
3. **Improve matched agreement** – push toward 50%
4. **Keep cost in check** – stay within budget

## Strategy catalogue (ranked by benefit/cost)
| # | Approach | Recall | Precision | Cost | Effort | Speed | Notes |
|---|----------|--------|-----------|------|--------|-------|-------|
| A | **Evidence quality gate** – reject vague evidence, require concrete file:line quotes with actual snippets | ↔ | ↑↑ | Low | Low | No change | Enforce in judge prompts/validation |
| B | **Static analysis filter** – run ruff/pyflakes/ESLint on claimed files; contradicting analysis → noise | ↔ | ↑↑ | Low | Low | Negligible | Highest ROI, easy to implement |
| C | **Repo-specific calibration** – use Week 10 verdicts to tune per-repo thresholds | ↑ | ↑ | Low | Medium | No change | Builds on existing infra |
| D | **Ensemble with consensus** – 2 independent judges per shard, require agreement or escalate to third | ↑ | ↑↑ | High | Medium | +40% | Better precision but costly |
| E | **Focus on high-noise repos** – apply stricter scrutiny to repos with high noise rate | ↑ | ↑ | Low | Low | Faster | Targeted approach |

## Week 11 concrete actions
1. **Tighten evidence requirements (A)**:
   - Reject evidence without file paths/line numbers
   - Require actual quoted snippets (min 10 chars)
   - Auto-flag generic phrases as insufficient
2. **Deploy static analysis filter (B)**:
   - Run appropriate linters per language on files cited
   - If linter reports issue contradicting claim → auto-classify as noise
   - Conservative: on linter failure → treat as hedge (not auto-noise)
3. **Recalibrate thresholds (C)**:
   - Compute per-repo TP/hedge/noise from Week 10
   - Adjust confidence cutoffs to minimize noise while preserving TP
   - Fallback to global threshold for repos with < 10 samples
4. **Generate worklists with shard size 12** for better context per judge
5. **Run review loop** on all changes, fix until clean, then execute Week 11 audit
6. **Collect metrics and iterate** if targets not met

## Targets
- Blind precision ≥ 60% (up from 54.8%)
- Noise rate ≤ 30% (down from 41.9%)
- Matched agreement ≥ 45% (up from 38.6%)
- Budget ≤ $100

## Rollback plan
If precision drops below 50% or noise exceeds 50%, revert to Week 10 settings for affected components.

**Next step:** Execute actions 1-4, run /review, fix findings, launch Week 11 adjudication.
