# Week 17 Plan: Checklist-Driven Review

## Executive Summary

Week 16 per-file probe: **0.9× lift** (17→15 comments, 52.9%→66.7% precision). Decision gate met (lift < 2×). Pivot to checklist-driven review.

**Week 17 goal:** Implement a category-checklist prompt that raises detection toward 15-25% (2.6-4.4× lift over v13) while keeping precision ≥ 0.45.

---

## Baseline

| Metric | Value |
|--------|-------|
| Detection (inline) | 5.7% (83/1451) |
| Precision (inline) | 0.525 |
| Blind TP rate (gold) | 77.3% |
| Yield | 0.832 comments/PR |
| Cost/cohort | $0.056 |
| Stability | 0 truncations, 0 404s |

**Gap to Macroscope:** ~8.5× (5.7% vs 48.31%)

---

## Week 17 Approach: Checklist-Driven Review

### Hypothesis

The model misses most ground-truth issues (recall 9.8-10.9% on 25-PR probe) because implicit review leaves attention allocation to the model's training distribution. A checklist forces explicit consideration of each review category.

### Design: Category Checklist

```python
# Pseudocode for the checklist prompt
def build_checklist_prompt(pr):
    categories = [
        ("Correctness", "Logic errors, incorrect assumptions, missing edge cases"),
        ("Security", "Injection, auth bypass, data exposure, unsafe defaults"),
        ("Performance", "Unnecessary allocations, N+1 queries, blocking I/O"),
        ("Maintainability", "Naming, complexity, duplication, API surface"),
        ("Testing", "Missing tests, weak assertions, untested paths"),
    ]
    
    for category, description in categories:
        # For each category, ask: "Does this PR have any {category} issues?"
        # If yes, report findings with path, line, severity, title, body
        # If no, state "No {category} issues found" with brief justification
```

### Expected Benefits

1. **Coverage:** Forces attention to categories the model might skip
2. **Consistency:** Each PR gets the same review structure
3. **Diagnostics:** Category-level failure analysis possible

### Risks

1. **Token overhead:** More output per PR (mitigate by capping per-category findings)
2. **False positives:** Checklist pressure may invent issues (mitigate by confidence gate)
3. **Diminishing returns:** If categories don't match GT distribution, lift may be modest

---

## Week 17 Execution Plan

### Phase 1: Implement Checklist Prompt (Days 1-2)
- [ ] Define 5-7 review categories in `engine/prompt.py`
- [ ] Implement `build_messages_checklist()` using existing message structure
- [ ] Add `PROMPT_VERSION_CHECKLIST = "v10"` (cache-busting)
- [ ] Unit test: checklist prompt renders correctly, category count stable

### Phase 2: Probe Validation (Days 3-4)
- [ ] Run 25-PR probe with checklist vs single-pass baseline
- [ ] Quantify: detection lift, precision, cost/PR, latency
- [ ] Decision gate: if checklist lift < 2× → iterate on categories or pivot

### Phase 3: Iterate & Cohort (Days 5-7)
- [ ] If lift ≥ 2×: optimize categories, run 200-PR cohort
- [ ] Compare: detection, precision, cost vs v13 baseline
- [ ] Adjudication worklist for gold-standard eval

### Phase 4: Decision & Ship (Days 8-10)
- [ ] If detection ≥ 15% (2.6× lift): iterate on ensemble/checklist depth
- [ ] If detection < 10%: investigate multi-pass or model-specific tuning
- [ ] Document findings, update plan for Week 18

---

## Success Metrics (Week 17 Targets)

| Metric | Baseline (v13) | Minimum | Target | Stretch |
|--------|----------------|---------|--------|---------|
| Detection (inline) | 5.7% | 10% | 20% | 25% |
| Precision (inline) | 0.525 | ≥ 0.45 | ≥ 0.50 | ≥ 0.55 |
| Blind TP rate (gold) | 77.3% | ≥ 70% | ≥ 75% | ≥ 80% |
| Cost/cohort | $0.056 | < $0.30 | < $0.20 | < $0.15 |
| Latency/PR | ~30s | < 3min | < 2min | < 90s |

---

## Risk Mitigation

| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| Checklist token bloat | High | Medium | Cap per-category findings to 3, enforce confidence gate |
| False positives | Medium | High | Keep v13 as fallback, ensemble averaging |
| Category mismatch with GT | Medium | High | Analyze v13 GT distribution, tune categories accordingly |
| Model resistance to structure | Low | Medium | Test with multiple models (DeepSeek, GLM) |

---

## Implementation Checklist

### Engine Changes
- [ ] `engine/prompt.py`: `build_messages_checklist()`, `PROMPT_VERSION_CHECKLIST`
- [ ] `engine/reviewer.py`: dispatch checklist via `pass_mode="checklist"`
- [ ] `engine/config.py`: add `pass_mode="checklist"` option

### Tests
- [ ] `tests/test_prompt.py`: checklist prompt structure, category count
- [ ] `tests/test_reviewer.py`: checklist dispatch, comment serialization

### Validation
- [ ] 25-PR probe (checklist vs single-pass)
- [ ] Category-level failure analysis
- [ ] 200-PR cohort if lift ≥ 2×

---

## Week 18 Preview (Contingent on Week 17 Results)

| Week 17 Outcome | Week 18 Direction |
|-----------------|-------------------|
| Detection ≥ 20% | Ensemble: checklist + per-file (if signal emerges) + model diversity |
| Detection 10-20% | Iterate categories, add severity weighting, 2-pass checklist |
| Detection < 10% | Multi-agent: category experts + synthesis pass |

---

## Dependencies & Prerequisites

- v13 GT issue distribution analysis (to tune checklist categories)
- Rate-limiting infrastructure (proven working from Week 16 probe)
- Comment serialization pipeline (updated Week 16)

---

## Sign-Off Criteria (Week 17 Complete)

- [ ] Checklist prompt implemented, tested, documented
- [ ] 25-PR probe completes with ≥ 2× lift over v13
- [ ] Precision ≥ 0.45, cost ≤ $0.20/cohort
- [ ] Category-level analysis completed
- [ ] Decision recorded for Week 18 direction

---

*Plan created: 2026-11-11 | Week 16 cycle complete (per-file failed) | Week 17 starts on approval*
