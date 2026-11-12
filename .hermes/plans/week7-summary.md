# Week 7 summary — v6 + verify (glm-5.3-flash) is the winning config

## Week 7 v3 (v6 + verify) — COMPLETE
- **200/200 PRs**, 186 comments (0.93/PR), 116 matched
- **Volume gates PASS**: 80 weak comments (≥60), 29 weak-A PRs (≥25)
- **Blind adjudication worklist**: 51 PRs, 70 unmatched comments, 7 shards
- **Cost**: ~$0.38 total (within $50 cap)

## Diagnostic findings (root cause identified)
| Config | Volume (comments/200) | Key Metric |
|--------|----------------------|------------|
| v7 + verify (v2) | 77 | FAIL volume |
| v7, no verify | ~66 | FAIL volume |
| **v6, no verify** | **~178** | **PASS volume** |
| **v6 + verify (v3, Week 6 Arm V)** | **186** | **PASS volume, tp_rate 0.717, noise 0.075** |

**Root cause**: v7 prompt's mandatory `evidence_quote` requirement over-filters valid findings. The v6 prompt + verification is the proven winning configuration (Week 6 Arm V reproduced).

## Next steps (blocked on human adjudication)
1. **Human blind adjudication** required for 70 comments across 7 shards at:
   `data/iterations/week7-verify-v6-glm53flash-v1-blind-adjudication/`
2. After adjudication: validate verdicts → ingest → re-run gates
3. If true precision ≥ 0.85 AND noise ≤ 0.163 with volume maintained → **advance to Week 8 corpus-scale eval**

## Ranked approaches for future improvement
1. **v6 + verify (current)** — proven, PASS volume, tp_rate ~0.72, noise ~0.075
2. **v6 + verify + relaxed evidence_quote** — if adjudication shows noise > 0.163, relax v7's evidence requirement in v6
3. **Anchor enforcement** — if noise still high, tighten added-line anchor guard
4. **Matcher overhaul** — 82% false-match rate (Week 4) depresses human-matched precision; blind TP is true signal
5. **Corpus scale** — Week 8: full 3,484-PR run with v6+verify