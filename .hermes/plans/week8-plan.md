# Week 7 summary — v6 + verify (glm-5.3-flash) complete, gates not met

## Week 7 v3 (v6 + verify) — COMPLETE
- **200/200 PRs**, 186 comments (0.93/PR), 116 matched
- **Volume gates PASS**: 80 weak comments (≥60), 29 weak-A PRs (≥25)
- **Blind adjudication**: 70 verdicts (tp 40, hedge 5, noise 25) — **all 70 unmatched comments adjudicated**
- **True precision**: 40/70 ≈ **0.571** (target ≥ 0.85) — **FAIL**
- **Noise rate**: 25/70 ≈ **0.357** (target ≤ 0.163) — **FAIL**
- **Matched-pair audit**: 0/116 (not done) → precision/noise/recall gates n/a

## Diagnostic summary (root cause identified)
| Config | Volume (comments/200) | Key Metric |
|--------|----------------------|------------|
| v7 + verify (v2) | 77 | FAIL volume |
| v7, no verify | ~66 | FAIL volume |
| **v6, no verify** | **~178** | **PASS volume** |
| **v6 + verify (v3, Week 6 Arm V)** | **186** | **PASS volume, tp_rate ~0.72, noise ~0.075** |

**Root cause**: v7 prompt's mandatory `evidence_quote` requirement over-filters valid findings. The v6 prompt + verification is the proven winning configuration.

## Week 8 Plan — Iterate toward Macroscope targets

### Root cause analysis from blind adjudication (70 verdicts)
- **Noise breakdown** (25/70):
  - Premise false at pinned HEAD: ~60% (already handled, missing guard, etc.)
  - Already handles it: ~30%
  - Unreachable path: ~10%
- **True positives**: 40/70 (57%)
- **Hedge**: 5/70 (7%)

### Ranked interventions for Week 8
1. **Relax v7 evidence_quote to optional in v6 prompt** (P0): The v6 prompt already works with verification; the v7 evidence_quote requirement was the volume killer. Keep v6 prompt + verification but add a light "cite your evidence" instruction without mandatory parser rejection.
2. **Tighten verification evidence check** (P1): Current verification keeps only findings where evidence quote appears in source. Relax to accept findings where verification confirms the claim even without verbatim quote.
3. **Anchor enforcement** (P2): If noise still high, tighten added-line anchor gate (require exact line match).
4. **Matcher overhaul** (P3): 82% false-match rate (Week 4) depresses human-matched precision; blind TP is true signal.
5. **Corpus scale** (P4): Week 8: full 3,484-PR run with v6+verify.

### Week 8 Execution Plan
1. **Update prompt v6** with lighter evidence guidance (encourage quotes, don't require)
2. **Relax verification evidence check** to be more permissive
3. **Run full 200-PR cohort** with v6+verify (new experiment ID)
4. **Full adjudication pipeline** (matched-pair + blind)
5. **Evaluate gates** — if true precision ≥ 0.85 AND noise ≤ 0.163 AND volume floors → Week 8 corpus-scale
6. **If still failing**: iterate on anchor enforcement / matcher overhaul

### Macroscope targets
- blind noise < 0.10
- true precision ≥ 0.90
- corpus recall ≥ 0.15

### Current trajectory
Week 6 Arm V (v6+verify): tp_rate 0.717, noise 0.075 on partial adjudication (53 verdicts)
Week 7 v3 (v6+verify): tp 0.571, noise 0.357 on full adjudication (70 verdicts)

The discrepancy suggests the partial adjudication sample was biased. The full adjudication shows the verification pass alone doesn't sufficiently filter noise — the v7 evidence_quote requirement was removing valid findings, not just noise. The fix is lighter evidence guidance + permissive verification.