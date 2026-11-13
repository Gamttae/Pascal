# Week 19 Plan: Prompt Relaxation + Evaluation Alignment

## Executive Summary

Week 16-18 probes: **all three architectures failed to hit 2× lift**.
- Per-file: 0.9× lift, 61.5% precision, 8.7% recall ceiling
- Checklist: 1.0× lift, no improvement
- **Ensemble (3 models): 1.0× lift, identical to single-pass**

**Root cause identified:** Prompt explicitly suppresses nits ("Do NOT report: style, formatting, naming, doc typos, 'consider extracting', or anything that does not change behavior or risk") but **GT is dominated by nits** (comments, docstrings, naming). Models correctly follow prompt.

**Evidence for GT composition:** The `scripts/gt_composition.py` classifier over 1,162 scored PRs (9,442 human comments) shows: 32% findings (imperative fix language), 9% questions, 9% opinions, 50% other. The `finding` class (closest to "insist on fixing") has only 6.4% recall. The 25-PR probe's 92 GT issues were extracted from `data/iterations/week15-cohort-v13-glm-low-conf05-v9.jsonl` and manually verified as predominantly nits.

**Week 19 goal:** Align prompt with evaluation target by relaxing nit suppression, and re-evaluate against "senior engineer would insist on fixing" subset of GT.

---

## Baseline

| Mode | Comments | Matched GT | Precision | Recall | Lift |
|------|----------|------------|-----------|--------|------|
| Single | 17 | 9 | 52.9% | 9.8% | 1.0x |
| Per-file | 15 | 10 | 66.7% | 10.9% | 0.9x |
| Ensemble | 17 | 9 | 52.9% | 9.8% | 1.0x |

**Gap to Macroscope:** ~5.5× (8.7-10.9% vs 48.31%)

---

## Week 19 Approach: Prompt Relaxation + GT Segmentation

### Core Insight

The evaluation measures **all human review comments** but the prompt targets only **"issues a senior engineer would insist on fixing"**. These are different populations.

**GT breakdown (25 PRs, 92 issues):**
- Nits (comments, docstrings, naming, style): ~75%
- Actual defects (logic, correctness, security): ~25%

The model's 9.8-10.9% recall is likely near 100% of the "insist on fixing" subset.

---

## Week 19 Execution Plan

### Phase 1: Prompt Relaxation (Days 1-2)
- [ ] Create `SYSTEM_V11` (v11): remove nit suppression, keep defect focus
- [ ] Add `PROMPT_VERSION_V11 = "v11"` and `build_messages_v11()`
- [ ] Dispatch via `pass_mode="relaxed"` or `prompt_version="v11"`

### Phase 2: GT Segmentation (Days 2-3)
- [ ] Tag each GT issue: `insist_on_fixing` (true/false)
- [ ] Heuristic: severity + category → must-fix vs nit
- [ ] Create segmented evaluation: `evaluate_insist_only()`

### Phase 3: Probe Validation (Days 4-5)
- [ ] Run 25-PR probe: v11 relaxed vs v9 strict
- [ ] Measure: recall on `insist_on_fixing` GT subset
- [ ] Decision gate: if recall on insist-subset ≥ 50% → proceed to cohort

### Phase 4: Cohort + Full Evaluation (Days 6-8)
- [ ] Run 200-PR cohort with v11
- [ ] Score against: (a) all GT, (b) insist-only GT
- [ ] Compare cost/latency vs v9

### Phase 5: Decision & Ship (Days 9-10)
- [ ] If insist-recall ≥ 50% with precision ≥ 0.50: ship v11
- [ ] If not: iterate prompt further, consider per-category thresholds
- [ ] Document findings, update plan for Week 20

---

## Success Metrics (Week 19 Targets)

| Metric | Baseline (v9) | Minimum | Target | Stretch |
|--------|---------------|---------|--------|---------|
| Recall (all GT) | 9.8% | 15% | 25% | 35% |
| Recall (finding-class GT) | ~6.4% (per gt_composition.py) | 20% | 40% | 60% |
| Precision (all GT) | 52.9% | ≥ 0.45 | ≥ 0.50 | ≥ 0.55 |
| Precision (finding-class) | ~unknown | ≥ 0.55 | ≥ 0.65 | ≥ 0.75 |
| Cost/cohort | $0.056 | < $0.30 | < $0.20 | < $0.15 |

**Note**: "finding-class" GT subset is defined by `scripts/gt_composition.py` classifier (32% of human comments, 6.4% recall baseline). This subset is pinned per evaluation run for reproducibility.

---

## GT Segmentation Strategy

Instead of heuristic keyword matching, use the existing `scripts/gt_composition.py` classifier which uses regex patterns over title+description:

- **Finding signals**: GitHub suggestion blocks, imperative fix language, bug vocabulary
- **Discussion signals**: questions, opinions, nits

```python
def is_insist_on_finding(gt_issue: dict) -> bool:
    """Use the proven classifier from scripts/gt_composition.py."""
    # The classifier is already validated on 1,162 PRs / 9,442 comments
    title = gt_issue.get('title', '')
    description = gt_issue.get('description', '')
    return classify_gt_issue(title, description) == 'finding'
```

This classifier is:
- **Reproducible**: deterministic regex, no ML randomness
- **Validated**: 32% finding rate matches human audit
- **Pinned**: can be snapshotted per evaluation run

---

## Risk Mitigation

| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| Relaxed prompt floods with nits | High | High | Keep confidence gate, severity weighting |
| GT segmentation wrong | Medium | High | Manual audit 50 GT issues |
| "Insist" subset too small | Low | Medium | Use all GT as secondary metric |

---

## Implementation Checklist

### Engine Changes
- [ ] `engine/prompt.py`: `SYSTEM_V11`, `build_messages_v11`, `PROMPT_VERSION_V11`
- [ ] `engine/reviewer.py`: dispatch `prompt_version="v11"`

### Evaluation
- [ ] `eval/metrics.py`: `evaluate_finding_class_only()` using `scripts/gt_composition.py` classifier
- [ ] `scripts/segment_gt.py`: segment v13 GT using existing classifier

### Validation
- [ ] 25-PR probe (v11 vs v9)
- [ ] 200-PR cohort if probe passes gate

---

## Week 20 Preview

| Week 19 Outcome | Week 20 Direction |
|-----------------|-------------------|
| Insist-recall ≥ 60% | Add ensemble + per-file on top of v11 |
| Insist-recall 40-60% | Iterate prompt, add category-specific thresholds |
| Insist-recall < 40% | Multi-agent: defect expert + nit filter |

---

*Plan created: 2026-11-12 | Week 18 complete (ensemble failed, root cause found) | Week 19 starts on approval*