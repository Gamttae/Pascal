# Week 21 Plan: Multi-Agent — Category Experts + Synthesis

## Executive Summary

**Week 20 outcome:** ensemble-v11 timed out (3-model sequential calls exceeded latency budget). Pivot to multi-agent architecture.

**Week 21 goal:** Implement a multi-agent review system where category-specific "expert" reviewers each specialize in one defect class (correctness, security, performance, style, etc.), feeding findings into a synthesis pass that dedupes, ranks, and produces the final review.

## Baseline (Week 19 probe, 25 PRs, 82 GT issues)

| Mode | Comments | Matched | Precision | Recall | Finding-class recall |
|------|----------|---------|-----------|--------|---------------------|
| v9 (strict) | 7 | 2/82 | 0.286 | 2.4% | 1/20 (5.0%) |
| v11 (relaxed) | 14 | 9/82 | 0.643 | 11.0% | 2/20 (10.0%) |

**Gap to Macroscope:** ~4.4× (11.0% vs 48.31%)

---

## Week 21 Approach: Category Experts + Synthesis

### Hypothesis

A single prompt trying to cover all defect categories is diluted. Specialized "expert" prompts per category (correctness, security, performance, style, documentation) will produce higher-quality findings per category. A synthesis pass then merges, dedupes, and ranks across categories.

### Architecture

```
PR → [Correctness Expert] → findings
    → [Security Expert]   → findings
    → [Performance Expert] → findings
    → [Style Expert]      → findings
    → [Docs Expert]       → findings
    ↓
Synthesis Agent (dedupe + rank + format)
    ↓
Final Review
```

### Design

```python
# engine/reviewer.py additions

EXPERT_CATEGORIES = [
    "correctness",      # logic bugs, crashes, incorrect behavior
    "security",         # injection, auth bypass, data exposure
    "performance",      # O(n²) loops, redundant queries, memory leaks
    "style",            # naming, formatting, conventions
    "documentation",    # missing docs, unclear comments, outdated docs
    "maintainability",  # complexity, duplication, coupling
]

def review_multi_agent(pr: dict, settings: Settings, *, budget=None) -> list[Comment]:
    """Run category experts in parallel, then synthesize."""
    from dataclasses import replace
    
    if budget is None:
        budget = ReviewBudget(...)

    # Split budget: one share per expert + synthesis
    num_parts = len(EXPERT_CATEGORIES) + 1
    part_budget = budget.for_batch(num_parts)

    all_findings: list[Comment] = []
    for category in EXPERT_CATEGORIES:
        expert_settings = replace(settings, expert_category=category)
        try:
            comments: list[Comment] = review_pr(pr, settings=expert_settings, budget=part_budget)
            all_findings.extend(comments)
        except Exception:
            continue

    # Synthesis: dedupe by (path, line), keep highest confidence; sort by severity
    return _dedupe_comments(all_findings)
```

### Prompt Strategy

Each expert prompt uses `SYSTEM_V11` as base but adds a category-specific directive:

```
You are a senior code reviewer specializing in [CATEGORY].
Focus EXCLUSIVELY on [category-specific guidance].
Do NOT report issues outside your specialty.
```

---

## Week 21 Execution Plan

### Phase 1: Expert Prompts (Days 1-2)
- [ ] Create `SYSTEM_CORRECTNESS`, `SYSTEM_SECURITY`, `SYSTEM_PERFORMANCE`, `SYSTEM_STYLE`, `SYSTEM_DOCS`, `SYSTEM_MAINTAINABILITY`
- [ ] Add `build_messages_expert(category)` dispatcher
- [ ] Update `review_pr` to handle `expert_category` in settings

### Phase 2: Synthesis (Days 3-4)
- [ ] Implement `review_multi_agent` in `engine/reviewer.py`
- [ ] Add synthesis dedupe + rank logic (reuse `_dedupe_comments` + severity sort)

### Phase 3: Probe Validation (Days 5-6)
- [ ] Run 25-PR probe: multi-agent vs v11 single-pass
- [ ] Decision gate: if lift ≥ 1.5× → proceed to cohort

### Phase 4: Cohort + Full Evaluation (Days 7-9)
- [ ] Run 200-PR cohort with best config
- [ ] Score against finding-class GT
- [ ] Adjudication worklist for gold-standard eval

### Phase 5: Decision & Ship (Day 10)
- [ ] If detection ≥ 20%: iterate expert count + model diversity
- [ ] If detection < 15%: add verification pass, ensemble per expert
- [ ] Document findings, update plan for Week 22

---

## Success Metrics (Week 21 Targets)

| Metric | Baseline (v11) | Minimum | Target | Stretch |
|--------|----------------|---------|--------|---------|
| Recall (all GT) | 11.0% | 15% | 25% | 35% |
| Recall (finding-class) | 10.0% | 20% | 40% | 60% |
| Precision (all GT) | 0.643 | ≥ 0.55 | ≥ 0.60 | ≥ 0.65 |
| Precision (finding-class) | 0.143 | ≥ 0.55 | ≥ 0.65 | ≥ 0.75 |
| Cost/cohort | $0.056 | < $0.50 | < $0.30 | < $0.20 |
| Latency/PR | ~60s | < 3min | < 2min | < 90s |

---

## Risk Mitigation

| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| Cost explosion (6× models) | High | High | Per-expert budget cap, probe only |
| Latency (6× sequential) | Medium | Medium | Parallel dispatch, max 3 concurrent |
| Category boundary ambiguity | Medium | Medium | Clear category definitions, few-shot examples |
| Synthesis quality | Medium | High | Reuse proven `_dedupe_comments`, severity sort |

---

## Implementation Checklist

### Engine Changes
- [ ] `engine/prompt.py`: Expert system prompts + `build_messages_expert`
- [ ] `engine/reviewer.py`: `review_multi_agent`, expert dispatch
- [ ] `engine/config.py`: Add `expert_category` to Settings

### Tests
- [ ] `tests/test_multi_agent.py`: category dispatch, synthesis dedupe, budget split

### Validation
- [ ] 25-PR multi-agent probe
- [ ] 200-PR cohort with best config
- [ ] Finding-class evaluation

---

## Week 22 Preview

| Week 21 Outcome | Week 22 Direction |
|-----------------|-------------------|
| Detection ≥ 25% | Add verification pass, 2-model ensemble per expert |
| Detection 15-25% | Iterate expert set, add domain-specific few-shot |
| Detection < 15% | Hierarchical agents (triage → experts → synthesis) |

---

*Plan created: 2026-11-14 | Week 20 complete (ensemble-v11 timed out) | Week 21 starts on approval*