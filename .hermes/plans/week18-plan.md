# Week 18 Plan: Ensemble + Multi-Pass Review

## Executive Summary

Week 16-17 probes: **neither per-file nor checklist achieved 2× lift**.
- Per-file: 1.3× lift, 61.5% precision, but 8.7% recall ceiling
- Checklist: 1.0× lift, no improvement over single-pass
- GT is 92 issues across 25 PRs (3.7/PR), 75% are nits (comments, docstrings, naming)

**Week 18 goal:** Combine ensemble diversity + multi-pass verification to push recall toward 20-30% while keeping precision ≥ 0.50.

---

## Baseline

| Metric | Single | Per-file | Checklist |
|--------|--------|----------|-----------|
| Comments | 10 | 13 | 10 |
| Matched GT | 2 | 8 | 2 |
| Precision | 20% | 61.5% | 20% |
| Recall | 2.2% | 8.7% | 2.2% |

**Gap to Macroscope:** ~5.5× (8.7% vs 48.31%)

---

## Week 18 Hypothesis

The model misses GT nits because the prompt explicitly suppresses them ("Do NOT report: style, formatting, naming..."). Macroscope's 48.31% likely counts all human review activity, not just "insist on fixing" issues.

**Ensemble diversity** (different models = different attention patterns) + **multi-pass verification** (generate → filter) should capture more GT without inflating noise.

---

## Week 18 Approach: Ensemble + Multi-Pass

### Design

```python
# Ensemble: run 3 models independently, union findings
def review_ensemble(pr, settings, budget):
    models = ["deepseek/deepseek-v4.1-flash-1017", 
              "z-ai/glm-5.3-flash", 
              "baidu/ernie-5.5-flash-preview:free"]
    all_findings = []
    for model in models:
        model_settings = replace(settings, model=model)
        findings = review_pr(pr, model_settings, budget=budget/3)
        all_findings.extend(findings)
    return dedupe_union(all_findings)

# Multi-pass: generate → self-verify
def review_multi_pass(pr, settings, budget):
    pass1 = review_pr(pr, settings, budget=budget/2)
    pass2 = self_verify(pr, pass1, settings, budget=budget/2)
    return pass2  # only verified findings survive
```

### Key Changes

1. **Ensemble**: Run 3 providers (DeepSeek, GLM, Baidu) in parallel, union + dedupe
2. **Multi-pass**: Second pass reviews first-pass findings for grounding/confidence
3. **GT alignment**: Also evaluate against ALL human review comments (not just inline line comments) to measure true coverage

---

## Week 18 Execution Plan

### Phase 1: Ensemble Probe (Days 1-3)
- [ ] Add `pass_mode="ensemble"` to config + reviewer
- [ ] Implement ensemble dispatch: 3 models, parallel, union + dedupe
- [ ] Run 25-PR probe: ensemble vs single-pass
- [ ] Decision gate: if ensemble lift < 2× → iterate model set or add multi-pass

### Phase 2: Multi-Pass Probe (Days 4-5)
- [ ] Add `pass_mode="multi_pass"` 
- [ ] Implement second pass: verify findings against diff + context
- [ ] Run 25-PR probe: multi-pass + ensemble combo
- [ ] Measure: recall lift, precision, cost/PR

### Phase 3: Cohort + GT Alignment (Days 6-8)
- [ ] Run 200-PR cohort with best mode
- [ ] Also score against full human review corpus (all comment types)
- [ ] Adjudication worklist for gold-standard eval

### Phase 4: Decision & Ship (Days 9-10)
- [ ] If detection ≥ 20%: iterate ensemble depth + model diversity
- [ ] If detection < 10%: investigate multi-agent (category specialists + synthesis)
- [ ] Document findings, update plan for Week 19

---

## Success Metrics (Week 18 Targets)

| Metric | Baseline (best) | Minimum | Target | Stretch |
|--------|-----------------|---------|--------|---------|
| Detection (inline) | 8.7% | 15% | 25% | 35% |
| Precision (inline) | 61.5% | ≥ 0.50 | ≥ 0.55 | ≥ 0.60 |
| Cost/cohort | $0.056 | < $0.50 | < $0.30 | < $0.20 |
| Latency/PR | ~40s | < 3min | < 2min | < 90s |
| Full GT coverage | 8.7% | 20% | 35% | 45% |

---

## Risk Mitigation

| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| Cost explosion (3× models) | High | High | Per-model budget cap, ensemble only on probe |
| Latency (parallel + multi-pass) | Medium | Medium | Async calls, max 3 concurrent |
| Precision drop (union = more noise) | Medium | High | Confidence gate, dedupe by (path,line) |
| Model correlation (all miss same GT) | Medium | Medium | Choose diverse model architectures |

---

## Implementation Checklist

### Engine Changes
- [ ] `engine/config.py`: add `pass_mode="ensemble" | "multi_pass"`
- [ ] `engine/reviewer.py`: `review_pr_ensemble()`, `review_pr_multi_pass()`
- [ ] `engine/client.py`: multi-provider parallel dispatch with budget split

### Tests
- [ ] `tests/test_ensemble.py`: union dedupe, budget split
- [ ] `tests/test_multi_pass.py`: verification pass logic

### Validation
- [ ] 25-PR ensemble probe
- [ ] 25-PR multi-pass probe
- [ ] 200-PR cohort with best config
- [ ] Full GT evaluation (all comment types)

---

## Week 19 Preview

| Week 18 Outcome | Week 19 Direction |
|-----------------|-------------------|
| Detection ≥ 25% | Add synthesis pass (cross-file), 4-model ensemble |
| Detection 15-25% | Iterate model set (add Qwen, Mixtral), tune confidence |
| Detection < 15% | Multi-agent: category experts + synthesis |

---

## Dependencies

- Week 17 probe results (committed)
- Provider diversity: 3+ working routes (DeepSeek, GLM, Baidu — verified)
- Rate-limiting infrastructure (proven)

---

## Sign-Off Criteria (Week 18 Complete)

- [ ] Ensemble + multi-pass implemented, tested
- [ ] 200-PR cohort completes with ≥ 2× lift over v13
- [ ] Precision ≥ 0.50, cost ≤ $0.30/cohort
- [ ] Full GT evaluation (all human review comments) completed
- [ ] Decision recorded for Week 19

---

*Plan created: 2026-11-11 | Week 17 cycle complete (checklist failed) | Week 18 starts on approval*