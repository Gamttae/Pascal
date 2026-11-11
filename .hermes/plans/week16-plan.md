# Week 16 Plan: Break the Single-Pass Ceiling

## Executive Summary

Week 15 conclusively proved: **the single-pass architecture is the recall bottleneck**. The v9 prompt (+57% detection, 2.5× yield) cracked the wall but the ~8.5× gap to Macroscope (5.7% vs 48.31% detection) cannot be closed by prompt/config tuning alone. The per-file probe (7/25 PRs before 429 rate limit) confirmed: **6.25× more comments** (23 vs 4) on multi-file PRs with same/better GT matching.

**Week 16 goal:** Implement and validate a per-file decomposition pass that raises detection toward 20-30% (2-4× lift) while keeping precision ≥0.50 and cost <5×.

---

## Ship Arm (Week 15 v13 Baseline)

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

## Week 16 Approach: Per-File Decomposition Pass

### Hypothesis
The single-pass model processes all files in one context window, diluting attention. A per-file (or small-group) pass forces focused attention per changed file, then unions/dedupes findings.

### Design: Per-File Pass v2

```python
# Pseudocode for the new review flow
def review_pr_per_file(pr, settings, budget):
    files = [f for f in pr['files'] if f.get('patch')]
    all_findings = []
    
    # Group small files together to amortize call overhead
    groups = group_files(files, max_files_per_call=2, max_tokens_per_call=8000)
    
    for group in groups:
        findings = review_file_group(pr, group, settings, budget)
        all_findings.extend(findings)
    
    # Union + dedupe by (path, line)
    return dedupe_union(all_findings)
```

### Grouping Strategy
- **Small files** (patch < 2000 tokens): group 2-3 per call
- **Medium files** (2000-8000 tokens): 1 per call  
- **Large files** (>8000 tokens): split by logical sections (functions/classes)

### Union/Dedupe Logic
- Key: `(path, line)` — exact line match
- Tie-break: keep highest confidence
- Preserve: all unique (path, line, category) tuples

---

## Week 16 Execution Plan

### Phase 1: Complete Per-File Probe (Days 1-2)
- [ ] Add exponential backoff + rate limiting to per-file probe
- [ ] Complete 25-PR sample with 3s delay between calls
- [ ] Quantify: lift, cost/PR, latency, precision/recall delta
- [ ] Decision gate: if per-file lift < 2× → pivot to checklist-driven pass

### Phase 2: Implement Per-File Pass v2 (Days 3-5)
- [ ] Add `REVIEW_PASS_MODE=single|per_file|checklist` config
- [ ] Implement file grouping logic in `engine/reviewer.py`
- [ ] Add union/dedupe post-processing
- [ ] Add per-call budget splitting (total budget / n_calls)
- [ ] Unit tests for grouping, dedupe, budget splitting

### Phase 3: Cohort Validation (Days 6-8)
- [ ] Run 25-PR validation cohort (per-file v9)
- [ ] Run 200-PR full cohort (per-file v9 + ensemble)
- [ ] Compare: detection, precision, cost, latency vs v13 baseline
- [ ] Adjudication worklist generation for gold-standard eval

### Phase 4: Decision & Iterate (Days 9-10)
- [ ] If detection ≥ 15% (2.6× lift): iterate on pass depth (2-pass, checklist)
- [ ] If detection < 10%: investigate checklist-driven / multi-pass
- [ ] Document findings, update plan for Week 17

---

## Success Metrics (Week 16 Targets)

| Metric | Baseline (v13) | Minimum | Target | Stretch |
|--------|----------------|---------|--------|---------|
| Detection (inline) | 5.7% | 10% | 20% | 30% |
| Precision (inline) | 0.525 | ≥ 0.45 | ≥ 0.50 | ≥ 0.55 |
| Blind TP rate (gold) | 77.3% | ≥ 70% | ≥ 75% | ≥ 80% |
| Cost/cohort | $0.056 | < $0.30 | < $0.20 | < $0.15 |
| Latency/PR | ~30s | < 3min | < 2min | < 90s |

---

## Risk Mitigation

| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| Rate limits (429) | High | Medium | Exponential backoff, provider diversity, BYOK option |
| Cost explosion | Medium | High | Per-call budget caps, max total budget guard |
| Precision drop | Medium | Medium | Confidence gate on union, keep v13 as fallback |
| Latency spike | Medium | Medium | Parallel file groups (max 4 concurrent) |
| Dedupe misses | Low | Medium | Unit tests for (path,line) dedupe edge cases |

---

## Implementation Checklist

### Engine Changes
- [ ] `engine/config.py`: add `pass_mode`, `files_per_call`, `max_parallel_calls`
- [ ] `engine/reviewer.py`: `review_pr_per_file()` with grouping logic
- [ ] `engine/client.py`: per-call budget splitting
- [ ] `eval/benchmark.py`: pass-mode dispatch in `process_one()`

### Tests
- [ ] `tests/test_per_file_grouping.py`: grouping logic, token budgets
- [ ] `tests/test_union_dedupe.py`: (path,line) dedupe, confidence tie-break
- [ ] `tests/test_budget_splitting.py`: per-call budget sums to total

### Validation
- [ ] 25-PR probe completion with rate limiting
- [ ] 200-PR cohort (per-file v9)
- [ ] Ensemble: per-file GLM+v9 + per-file DeepSeek+v9
- [ ] Adjudication worklist + gold-standard eval

---

## Week 17 Preview (Contingent on Week 16 Results)

| Week 16 Outcome | Week 17 Direction |
|-----------------|-------------------|
| Detection ≥ 20% | Add 2nd pass (review own findings) + checklist |
| Detection 10-20% | Checklist-driven pass (category-specific prompts) |
| Detection < 10% | Multi-agent: per-file + cross-file synthesis pass |

---

## Dependencies & Prerequisites

- Rate-limit handling in `engine/client.py` (exponential backoff, jitter)
- Provider BYOK support for rate-limit isolation
- Persistent artifact store for adjudication files (fix auto-delete)

---

## Sign-Off Criteria (Week 16 Complete)

- [ ] Per-file pass implemented, tested, documented
- [ ] 200-PR cohort run with per-file v9 completes
- [ ] Detection lift ≥ 2× (≥ 11% inline) with precision ≥ 0.45
- [ ] Cost ≤ $0.20/cohort, latency ≤ 2min/PR
- [ ] Gold-standard adjudication worklist generated
- [ ] Decision recorded for Week 17 direction

---

*Plan created: 2026-11-09 | Week 15 cycle complete | Week 16 starts on approval*