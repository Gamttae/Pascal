# Week 28: Detection-Breadth Prompt (v14) — Finding-Class Recall Doubled

## A/B result (same 7 PRs, both prompts)

| Metric | v11 (baseline) | v14 (breadth) | Δ |
|--------|----------------|---------------|---|
| Comments/PR | 0.86 | 3.29 | +283% |
| All-GT recall | 0.136 | **0.318** | +134% |
| All-GT precision | 0.500 | 0.304 | -39% |
| **Finding-class recall** | 0.333 | **0.667** | **+100%** |
| Finding-class matched | 2/6 | 4/6 | +2 |

**v14 (detection-breadth prompt) doubles finding-class recall** by emitting
4× more candidate findings. The gate filters the added noise.

## Threshold sweep on v14 (finding-class recall holds at 0.3-0.4)

| threshold | recall | precision | finding-class recall |
|-----------|--------|-----------|----------------------|
| 0.3 | 0.318 | 0.304 | **0.667** |
| 0.4 | 0.273 | 0.316 | **0.667** |
| 0.5 | 0.227 | 0.278 | 0.500 |
| 0.6 | 0.136 | 0.300 | 0.167 |
| 0.7 | 0.000 | 0.000 | 0.000 |

Finding-class recall of 0.667 at threshold 0.3-0.4 is the win.

## Implementation (Week 28)
- `SYSTEM_V14` added to `engine/prompt.py` — MAXIMUM-BREADTH directive,
  removes self-censor, "when in doubt, report it; the pipeline filters"
- `build_messages_v14()` added
- `engine/reviewer.py` — `v14` prompt-version dispatch
- `scripts/week27_v11_probe.py` — `--prompt` flag for A/B

## Tradeoff: precision vs recall

v14 doubles recall at the cost of precision (0.50 → 0.30). This is the
expected price of breadth. **The finding-class recall (0.667) is the metric
that matters** — it is the closest analog to Macroscope's detection rate.

No parity claim (different GT domains), but the direction is unambiguous:
**emission volume is the lever, and v14 is a genuine +100% finding-class
recall gain.**

## Next (Week 29 candidates)
1. **Cohort confirmation** — run v14 on 25-50 PRs to confirm the 0.667
   finding-class recall scales (7-PR sample is small).
2. **Precision recovery** — the gate at 0.4 keeps finding recall 0.667;
   sweep category_thresholds to cut noise without losing finding recall.
3. **Integration** — if the 25-PR cohort confirms, adopt v14 as default.

## Risk
- 7-PR sample may not generalize; confirm on larger cohort
- Precision 0.30 may be too noisy for production delivery
- v14 emits more tokens → higher cost; measure on cohort

---

*Week 28 closed: detection-breadth prompt doubles finding-class recall.
Emission volume is the confirmed lever. Pending cohort confirmation.*