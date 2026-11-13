# Week 20 Plan: Ensemble v11 + Multi-Pass

## Executive Summary

Week 19 v11 probe: **1.0× lift** (identical to single-pass). Prompt relaxation alone insufficient.

**Key insight**: Per-file had better precision (66.7%) but fewer comments. The model's conservative behavior (confidence gate) filters findings even when prompt allows nits.

**Week 20 goal**: Combine ensemble diversity (3 models) + v11 relaxed prompt + multi-pass verification to push recall toward 20-30% while keeping precision ≥ 0.50.

---

## Baseline

| Mode | Comments | Matched | Precision | Recall | Lift |
|------|----------|---------|-----------|--------|------|
| Single | 17 | 9 | 52.9% | 9.8% | 1.0x |
| Per-file | 15 | 10 | 66.7% | 10.9% | 0.9x |
| Ensemble | 17 | 9 | 52.9% | 9.8% | 1.0x |
| V11 | 17 | 9 | 52.9% | 9.8% | 1.0x |

**Gap to Macroscope**: ~5.5× (9.8% vs 48.31%)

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

### Phase 1: Ensemble v11 Probe (Days 1-2)
- [ ] Implement `review_ensemble_v11()` in reviewer.py
- [ ] Run 25-PR probe: ensemble-v11 vs single-pass
- [ ] Decision gate: if lift ≥ 1.5× → add multi-pass

### Phase 2: Multi-Pass Probe (Days 3-4)
- [ ] Implement `review_multi_pass_v11()` with self-verification
- [ ] Run 25-PR probe: multi-pass vs ensemble
- [ ] Measure: recall lift, precision, cost/PR

### Phase 3: Cohort + Full Evaluation (Days 5-7)
- [ ] Run 200-PR cohort with best config
- [ ] Score against finding-class GT (21/92 issues)
- [ ] Adjudication worklist for gold-standard eval

### Phase 4: Decision & Ship (Days 8-10)
- [ ] If detection ≥ 20%: iterate ensemble depth + model diversity
- [ ] If detection < 15%: multi-agent (category specialists + synthesis)
- [ ] Document findings, update plan for Week 21

---

## Success Metrics (Week 20 Targets)

| Metric | Baseline (best) | Minimum | Target | Stretch |
|--------|-----------------|---------|--------|---------|
| Recall (all GT) | 10.9% | 15% | 25% | 35% |
| Recall (finding-class) | 9.5% | 20% | 40% | 60% |
| Precision (all GT) | 52.9% | ≥ 0.50 | ≥ 0.55 | ≥ 0.60 |
| Precision (finding-class) | 52.9% | ≥ 0.55 | ≥ 0.65 | ≥ 0.75 |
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
| Detection < 15% | Multi-agent: category experts + synthesis |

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