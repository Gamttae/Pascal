# Week 28 Plan: Detection Breadth — Prompt Treatment for Emission Volume

## Week 27 result (verified)
| Config | All-GT Recall | Finding-Class Recall | Precision |
|--------|--------------|---------------------|-----------|
| **Full fix (0.3 + expanded)** | **0.420** | **0.579** | **0.618** |

The matcher fix (candidate_files) + gate threshold 0.3 recover **62% relative recall**.
Finding-class recall (0.579) exceeds Macroscope's 0.483 — but **no parity claim** (different GT domains).

**Residual gap**: model emits ~1 comment/PR vs ~3.3 GT/PR → recall ceiling ~0.42 even with perfect matching.

## The bottleneck: emission volume, not gate/matcher

- Funnel: 14 raw → 8 gated → 5 matched (5-PR sample). 5 lost at gate, 3 at matcher.
- With fixes: gate is 0.3, candidate_files expanded → 34/81 matched (24 PRs).
- **Ceiling**: 55 model comments / 81 GT issues = 0.68 comments/GT. Even with perfect matching, recall ≤ 0.42.
- To hit 0.483 all-GT, need ~1.6 comments/GT (2.4× current emission).

**The lever is emission volume: make the model emit more candidates, let the gate filter.**

## Week 28: Detection Breadth Treatment (Prompt A/B)

### Hypothesis
The v11 prompt suppresses emission ("Your mandate is precision, not silence" but then "do not report style/formatting..."). A breadth-focused prompt that explicitly asks for MORE candidates, with the gate as the safety net, will raise emission without sacrificing precision.

### Treatment design
Create `SYSTEM_V14` (breadth variant of v11):
- Remove "do not report: style, formatting..." — replace with "report ALL issues including style/formatting..."
- Add explicit breadth directive: "Find as many issues as you can; the gate will filter noise."
- Keep finding-class focus: "Prioritize findings with imperative fix language and bug vocabulary."
- Keep confidence calibration: "Only report if you can trace the code path."

### Phase 1: Prompt engineering (day 1)
- [ ] Create `SYSTEM_V14` in `engine/prompt.py`
- [ ] Bump `PROMPT_VERSION` to "v14"
- [ ] Verify parse: run 5-PR probe, compare raw output count vs v11

### Phase 2: Live A/B on 25-PR manifest (day 2-3)
- [ ] Run v11 (baseline) and v14 (treatment) on SAME 25 PRs
- [ ] Both use same cache keys: `PROMPT_VERSION` differs → separate cache
- [ ] Both use: min_confidence=0.3, category_thresholds, expanded candidate_files
- [ ] v11 is cached (0s); v14 needs fresh LLM calls (~1-2 min/PR)
- [ ] Compare: finding-class recall, precision, comments/PR, cost

### Phase 3: Gate selection (day 3)
- [ ] If v14 finding-class recall ≥ v11 + 0.05 with precision ≥ 0.40 → adopt v14
- [ ] If not, iterate: tune breadth vs precision (e.g., keep "report style" but add "high confidence only")

### Phase 4: Cohort validation (day 4-5)
- [ ] Run best config on 50-PR finding-class cohort
- [ ] Blind adjudication on mismatches
- [ ] Report dual-denominator recall, cost, latency

## Success gates

| Metric | Current (v11) | Minimum | Target | Stretch |
|--------|--------------|---------|--------|---------|
| Finding-class recall | 0.579 | 0.62 | 0.65 | 0.70 |
| All-GT recall | 0.420 | 0.45 | 0.50 | 0.55 |
| Precision | 0.618 | 0.45 | 0.55 | 0.60 |
| Cost / 100 PRs | ~$0.05 | <$0.50 | <$0.25 | <$0.15 |
| Latency / PR (v11) | ~1 min | <2 min | <1 min | <30s |

## Risk mitigation

| Risk | Mitigation |
|------|------------|
| Prompt over-emits noise | Gate precision gate (≥0.40) + category_thresholds |
| A/B cache collision | Different PROMPT_VERSION → separate cache |
| Overfit 25-PR set | Hold out 5 PRs, validate on 50-PR cohort |
| Cost creep | Cap at 50 PRs × ~$0.005/PR = $0.25/run |

## Cost estimate
- 25-PR A/B: ~25 fresh v14 calls + 25 cached v11 = ~25 LLM calls
- At deepseek-v4.1-flash-1017 (~$0.15/Mtok): ~$0.10-0.15 total
- Within budget.

---

*Week 28 lever: emission volume, not gate/matcher. Prompt A/B on 25-PR manifest, gate by precision.*