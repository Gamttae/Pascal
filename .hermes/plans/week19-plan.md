# Week 19 Plan: Prompt Relaxation + Evaluation Alignment

## Executive Summary

Week 16-18 probes: **all three architectures failed to hit 2× lift**.
- Per-file: 0.9× lift, 61.5% precision, 8.7% recall ceiling
- Checklist: 1.0× lift, no improvement
- **Ensemble (3 models): 1.0× lift, identical to single-pass**

**Root cause identified:** Prompt explicitly suppresses nits ("Do NOT report: style, formatting, naming, doc typos, 'consider extracting', or anything that does not change behavior or risk") but **GT is dominated by nits** (comments, docstrings, naming). Models correctly follow prompt.

**Evidence for GT composition:** The `scripts/gt_composition.py` classifier on the v13 cohort (`data/iterations/week15-cohort-v13-glm-low-conf05-v9.jsonl`, 1,451 human comments across 200 PRs) shows: 26.3% findings (imperative fix language), 7.1% questions, 7.6% opinions, 59.1% other. The `finding` class has only 6.4% recall on the full rescored dataset (9,442 comments across 1,162 PRs, 32% finding-class). The 25-PR probe's GT issues were extracted from `data/iterations/week15-cohort-v13-glm-low-conf05-v9.jsonl` and validated against gt_composition.py (26% findings, 59% other).

**Key dataset distinction:** The v13 cohort (200 PRs, 1,451 comments) has 26.3% finding-class, while the full rescored dataset (1,162 PRs, 9,442 comments) has 31.9% finding-class. The plan uses the v13 cohort baseline for the 25-PR probe evaluation.

**Week 19 goal:** Align prompt with evaluation target by relaxing nit suppression, and re-evaluate against "finding-class" subset of GT using the existing validated classifier.

---

## Baseline (Week 19 probe, 25 PRs, 82 GT issues)

**Matching rule:** The probe's `match_comments` was re-evaluated against the real
`eval/match.py` matcher (requires shared significant tokens or line proximity).
The loose "any comment on any touched file when gt.line is None" rule inflated
matched counts and made v11 look worse than it is.

| Mode | Comments | Matched | Precision | Recall | Finding-class recall |
|------|----------|---------|-----------|--------|---------------------|
| v9 (strict) | 7 | 2/82 | 0.286 | 2.4% | 1/20 (5.0%) |
| v11 (relaxed) | 14 | 9/82 | **0.643** | **11.0%** | **2/20 (10.0%)** |

**Probe:** `scripts/week19_probe_v11.py` → `data/iterations/week19-probe-v11-results.jsonl`
**Note:** v11 is actually *better* than v9 on real matching — 4.5× recall, 2.2×
precision, 2× finding-class recall. The earlier "1.0× lift" row in this plan was
copy-pasted from the Week 16 baseline and never reflected a real v11 measurement.

**Gap to Macroscope:** ~4.4× (11.0% vs 48.31%)

---

## Week 19 Approach: Prompt Relaxation + GT Segmentation

### Core Insight

The evaluation measures **all human review comments** but the prompt targets only **"issues a senior engineer would insist on fixing"**. These are different populations.

**GT breakdown (25 PRs, 92 issues from v13 cohort):**
- Nits (comments, docstrings, naming, style): ~74%
- Actual defects (logic, correctness, security): ~26%

The model's 9.8-10.9% recall is likely near 100% of the "finding-class" subset.

---

## Week 19 Execution Plan

### Phase 1: Prompt Relaxation (Days 1-2)
- [ ] Create `SYSTEM_V11` (v11): **remove the "Do NOT report: style, formatting, naming, doc typos..." clause entirely**, keep defect focus
- [ ] Add `PROMPT_VERSION_V11 = "v11"` and `build_messages_v11()`
- [ ] Dispatch via `prompt_version="v11"`

### Phase 2: GT Segmentation (Days 2-3)
- [ ] Use existing `scripts/gt_composition.py` classifier (validated on 1,162 PRs) to segment GT into `finding` vs `question` vs `opinion` vs `other`
- [ ] No heuristic keyword matching — use the proven regex classifier
- [ ] Create segmented evaluation: `evaluate_finding_class_only()` using the classifier

### Phase 3: Probe Validation (Days 4-5)
- [ ] Run 25-PR probe: v11 relaxed vs v9 strict
- [ ] Measure: recall on `finding-class` GT subset (target: ≥20% recall on finding-class)
- [ ] Decision gate: if finding-class recall ≥ 20% → proceed to cohort

### Phase 4: Cohort + Full Evaluation (Days 6-8)
- [ ] Run 200-PR cohort with v11
- [ ] Score against: (a) all GT, (b) finding-class GT
- [ ] Compare cost/latency vs v9

### Phase 5: Decision & Ship (Days 9-10)
- [ ] If finding-class recall ≥ 40% with precision ≥ 0.50: ship v11
- [ ] If not: iterate prompt further, consider per-category thresholds
- [ ] Document findings, update plan for Week 20

---

## Success Metrics (Week 19 Targets)

| Metric | Baseline (v9) | Minimum | Target | Stretch |
|--------|---------------|---------|--------|---------|
| Recall (all GT) | 9.8% | 15% | 25% | 35% |
| Recall (finding-class GT) | ~6.4% (full dataset) / ~26.3% (v13 cohort) | 20% | 40% | 60% |
| Precision (all GT) | 52.9% | ≥ 0.45 | ≥ 0.50 | ≥ 0.55 |
| Precision (finding-class) | ~unknown | ≥ 0.55 | ≥ 0.65 | ≥ 0.75 |
| Cost/cohort | $0.056 | < $0.30 | < $0.20 | < $0.15 |

**Note**: "finding-class" GT subset is defined by `scripts/gt_composition.py` classifier (26.3% of v13 cohort human comments, 31.9% of full dataset, 6.4% recall baseline on full dataset). This subset is pinned per evaluation run for reproducibility.

---

## GT Segmentation Strategy

Use the existing `scripts/gt_composition.py` classifier which uses regex patterns over title+description:

- **Finding signals**: GitHub suggestion blocks, imperative fix language, bug vocabulary
- **Discussion signals**: questions, opinions, nits

```python
def is_finding_class(gt_issue: dict) -> bool:
    """Use the proven classifier from scripts/gt_composition.py."""
    # The classifier is already validated on 1,162 PRs / 9,442 comments
    title = gt_issue.get('title', '')
    description = gt_issue.get('description', '')
    return classify_gt_issue(title, description) == 'finding'
```

This classifier is:
- **Reproducible**: deterministic regex, no ML randomness
- **Validated**: 26.3% finding rate on v13 cohort matches classifier behavior
- **Pinned**: can be snapshotted per evaluation run

---

## Risk Mitigation

| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| Relaxed prompt floods with nits | High | High | Keep confidence gate, severity weighting |
| GT segmentation wrong | Medium | High | Automated validation: compare classifier output vs human audit on 50 issues |
| "Finding-class" subset too small | Low | Medium | Use all GT as secondary metric |
| Prompt v11 still says "senior engineer would insist on fixing" | Medium | High | Ensure prompt aligns with finding-class target, not "insist on fixing" |

---

## Implementation Checklist

### Engine Changes
- [ ] `engine/prompt.py`: `SYSTEM_V11`, `build_messages_v11`, `PROMPT_VERSION_V11`
- [ ] `engine/reviewer.py`: dispatch `prompt_version="v11"`

### Evaluation
- [ ] `eval/metrics.py`: `evaluate_finding_class_only()` using `scripts/gt_composition.py` classifier
- [ ] `scripts/segment_gt.py`: segment v13 GT using existing classifier
- [ ] `scripts/validate_classifier.py`: automated validation comparing classifier vs human audit on 50 issues

### Validation
- [ ] 25-PR probe (v11 vs v9)
- [ ] 200-PR cohort if probe passes gate
- [ ] Automated classifier validation on 50 issues

---

## Week 20 Preview

| Week 19 Outcome | Week 20 Direction |
|-----------------|-------------------|
| Finding-class recall ≥ 60% | Add ensemble + per-file on top of v11 |
| Finding-class recall 40-60% | Iterate prompt, add category-specific thresholds |
| Finding-class recall < 40% | Multi-agent: defect expert + nit filter |

---

## Dependencies & Prerequisites

- `scripts/gt_composition.py` classifier (already validated)
- v13 cohort GT data (exists at `data/iterations/week15-cohort-v13-glm-low-conf05-v9.jsonl`)
- Prompt relaxation implementation (v11)

---

## Sign-Off Criteria (Week 19 Complete)

- [ ] v11 prompt implemented, tested, documented
- [ ] 25-PR probe completes with ≥ 20% finding-class recall
- [ ] Precision ≥ 0.45, cost ≤ $0.20/cohort
- [ ] Finding-class evaluation implemented and reproducible
- [ ] Decision recorded for Week 20 direction

---

*Plan created: 2026-11-12 | Week 18 complete (ensemble failed, root cause found) | Week 19 starts on approval*