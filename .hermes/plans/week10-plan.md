# Week 10 Audit Improvement Plan (GLM v6)

## Current state (Week 9)
- **Blind adjudication**: 31 comments → TP 6, Hedge 25, Noise 0 (Precision ≈ 19.4%, Recall proxy ≈ 100%)
- **Trend**: Larger shards and repo‑specific thresholds improved coverage but judges were more cautious, producing many hedges. Need to reduce hedges while maintaining high recall.

## Goals for Week 10
1. **Reduce hedges** – convert plausible hedges to TP or noise via better evidence.
2. **Improve precision** – get closer to Week 8 baseline (57%) or better.
3. **Control cost & runtime** – keep within budget.

## Strategy catalogue (ranked)
| # | Approach | Recall | Precision | Cost | Effort | Speed | Notes |
|---|----------|--------|-----------|------|--------|-------|-------|
| A | **Require concrete line quotes** – mandate evidence quoting actual source lines in judge prompts. | ↔ | ↑↑ | Low | Low | No change | Forces verification |
| B | **Pre-fetch sources in parallel** – download all referenced files before judging (with caching). | ↔ | ↑↑ | Low | Low | +5% | Reduces hedge from incomplete info |
| C | **Repo‑specific evidence thresholds** – adjust based on how verifiable each repo is. | ↑ | ↑ | Low | Medium | No change | Builds on Week 9 thresholds |
| D | **Ensemble judge agreement** – 2 judges per shard, require consensus or escalate. | ↑ | ↑ | High | Medium | +30% | Better calibration |
| E | **Focus on high‑traffic repos first** – apply full pipeline to apache/airflow, kedro-org/kedro. | ↑ | ↑ | Low | Low | Faster | Targeted improvement |
| F | **Auto‑noise via static analysis** – use ruff/pyflakes on claimed files. | ↔ | ↑↑ | Low | Low | Negligible | Implemented in plan, execute now |

## Week 10 actions
1. **Enforce quote requirement (A)** – update judge brief to require line numbers/quotes in evidence.
2. **Parallel pre‑fetch (B)** – add fetch script run before adjudication.
3. **Apply static analysis filter (F)** – run on all Week 10 shards.
4. **Increase confidence for well‑verified repos (C)** – raise cutoff for repos with low noise history.
5. **Run full pipeline** with shard size 15 (balance between 12 and 20).
6. **Review loop** until zero findings, then execute.

## Targets
- Precision ≥ 40% (up from 19.4%)
- Hedges ≤ 50% of comments (down from 80.6%)
- Noise ≤ 15%
- Stay within $100 budget

---
**Next step**: commit plan, run /review, execute Week 10 audit.
