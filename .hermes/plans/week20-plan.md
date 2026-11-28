# Week 20 Plan: Ensemble v11 + Multi-Pass

## Executive Summary

**Week 19 probe result (corrected):** v11 is *better* than v9 on the real
`eval/match.py` matcher — the probe's own `match_comments` rule was too loose
(any comment on any touched file when `gt.line is None`) and made v11 look
worse than it is.

| Mode | Comments | Matched | Precision | Recall | Finding-class recall |
|------|----------|---------|-----------|--------|---------------------|
| v9 (strict) | 7 | 2/82 | 0.286 | 2.4% | 1/20 (5.0%) |
| v11 (relaxed) | 14 | 9/82 | **0.643** | **11.0%** | **2/20 (10.0%)** |

**Root cause of the earlier "1.0× lift" verdict:** the probe's matching rule
inflated matched counts. Re-evaluated against `eval/match.py` (requires shared
significant tokens or line proximity), v11 is 4.5× recall and 2.2× precision
over v9.

**Week 20 goal:** stop chasing architectures that were measured against a broken
matcher. Fix the measurement, then evaluate ensemble v11 and multi-pass against
the real matcher.

---

## Baseline (Week 19 probe, 25 PRs, 82 GT issues)

| Mode | Comments | Matched | Precision | Recall | Finding-class recall |
|------|----------|---------|-----------|--------|---------------------|
| v9 (strict) | 7 | 2/82 | 0.286 | 2.4% | 1/20 (5.0%) |
| v11 (relaxed) | 14 | 9/82 | **0.643** | **11.0%** | **2/20 (10.0%)** |

**Note:** The "V11 | 17 | 9" row in the earlier plan was copy-pasted from the
Week 16 baseline and never reflected a real v11 measurement. The numbers above
are the actual v9-vs-v11 comparison from `scripts/week19_probe_v11.py` →
`data/iterations/week19-probe-v11-results.jsonl`, re-evaluated with
`eval/match.py`.

**Gap to Macroscope:** ~4.4× (11.0% vs 48.31%)

---

## Week 20 Approach: Ensemble v11 + Multi-Pass

### Hypothesis

Ensemble of 3 diverse models (DeepSeek, GLM, Baidu) each running v11 relaxed prompt, then union + dedupe, will capture findings that individual models miss. Multi-pass verification will filter noise.

### Design

```python
def review_ensemble_v11(pr, settings, budget):
    """Run v11 on 3 models, union + dedupe."""
    models = [
        "deepseek/deepseek-v4.1-flash-1017",
        "z-ai/glm-5.3-flash",
        "baidu/ernie-5.5-flash-preview:free",
    ]
    all_findings = []
    for model in models:
        model_settings = replace(settings, model=model, prompt_version="v11")
        findings = review_pr(pr, model_settings, budget=budget/3)
        all_findings.extend(findings)
    return dedupe_union(all_findings)

def review_multi_pass_v11(pr, settings, budget):
    """Generate → verify cycle."""
    pass1 = review_ensemble_v11(pr, settings, budget=budget/2)
    pass2 = self_verify(pr, pass1, settings, budget=budget/2)
    return pass2
```

---

## Week 20 Execution Plan

### Phase 1: Fix the measurement (Day 1)
- [x] `scripts/week19_probe_v11.py` `match_comments` now delegates to `eval/match.py`
- [ ] Add a regression test: probe matching must agree with `eval/match.py`
- [ ] Re-run the week16 probe with the corrected matcher to get a clean baseline

### Phase 2: Ensemble v11 probe (Days 2-3)
- [x] `review_ensemble_v11` already wired with `budget.for_ensemble(3)`
- [ ] Run 25-PR probe: ensemble-v11 vs single v11
- [ ] Decision gate: if lift ≥ 1.3× → add multi-pass

### Phase 3: Multi-pass probe (Days 4-5)
- [x] `review_multi_pass_v11` already implemented (ensemble gen → verify)
- [ ] Run 25-PR probe: multi-pass vs ensemble

### Phase 4: Cohort + Full Evaluation (Days 6-8)
- [ ] Run 200-PR cohort with best config
- [ ] Score against finding-class GT
- [ ] Adjudication worklist for gold-standard eval

### Phase 5: Decision & Ship (Days 9-10)
- [ ] If detection ≥ 20%: iterate ensemble depth + model diversity
- [ ] If detection < 15%: multi-agent (category specialists + synthesis)
- [ ] Document findings, update plan for Week 21

---

## Success Metrics (Week 20 Targets)

| Metric | Baseline (v11, 25-PR probe) | Minimum | Target | Stretch |
|--------|---------------------------|---------|--------|---------|
| Recall (all GT) | 11.0% | 15% | 25% | 35% |
| Recall (finding-class) | 10.0% | 20% | 40% | 60% |
| Precision (all GT) | 0.643 | ≥ 0.50 | ≥ 0.55 | ≥ 0.60 |
| Precision (finding-class) | 0.143 | ≥ 0.55 | ≥ 0.65 | ≥ 0.75 |
| Cost/cohort | $0.056 | < $0.50 | < $0.30 | < $0.20 |
| Latency/PR | ~60s | < 3min | < 2min | < 90s |

---

## Risk Mitigation

| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| Cost explosion (3× models) | High | High | Per-model budget cap, probe only |
| Latency (3× + multi-pass) | Medium | Medium | Async, max 3 concurrent |
| Precision drop (union = noise) | Medium | High | Confidence gate, dedupe by (path,line) |
| Model correlation | Medium | Medium | Diverse architectures |

---

## Implementation Checklist

### Engine Changes
- [ ] `engine/reviewer.py`: `review_ensemble_v11()`, `review_multi_pass_v11()`
- [ ] `engine/client.py`: multi-provider parallel dispatch with budget split
- [ ] `engine/config.py`: add `pass_mode="ensemble_v11" | "multi_pass_v11"`

### Tests
- [ ] `tests/test_ensemble.py`: union dedupe, budget split
- [ ] `tests/test_multi_pass.py`: verification pass logic

### Validation
- [ ] 25-PR ensemble-v11 probe
- [ ] 25-PR multi-pass probe
- [ ] 200-PR cohort with best config
- [ ] Finding-class evaluation (21/92 GT)

---

## Week 21 Preview

| Week 20 Outcome | Week 21 Direction |
|-----------------|-------------------|
| Detection ≥ 25% | Add synthesis pass, 4-model ensemble |
| Detection 15-25% | Iterate model set (Qwen, Mixtral), tune confidence |
| **Detection < 15% (Ensemble-v11 timed out)** | **Multi-agent: category experts + synthesis (Pivot)** |

---

## Dependencies

- v11 prompt (done)
- Ensemble dispatch (proven from Week 18)
- Finding-class evaluation (done)
- GT segmentation (done)

---

## Sign-Off Criteria (Week 20 Complete)

- [ ] Ensemble-v11 implemented, tested
- [ ] 200-PR cohort completes with ≥ 2× lift over v9
- [ ] Precision ≥ 0.50, cost ≤ $0.30/cohort
- [ ] Finding-class recall ≥ 20%
- [ ] Decision recorded for Week 21

---

*Plan created: 2026-11-12 | Week 19 complete (v11 failed) | Week 20 starts on approval*