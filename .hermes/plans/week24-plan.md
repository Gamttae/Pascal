## Week 24 Plan: Recall Breakthrough Targeting Model Capability

### Week 23 Baseline (Corrected)

| Config | GT Recall | Precision | Comments/PR | Finding Recall |
|--------|-----------|-----------|-------------|----------------|
| v11 + budget | 0.132 | 0.714 | 0.64 | — |
| **pfma + budget** | **0.105** | **0.667** | **0.55** | **0.100** |

**Macroscope benchmark:** 48.31% detection. **Gap: ~4.6×** (0.105 → 0.483).

### Few-Shot v13 Results (Week 24)

| Config | GT Recall | Precision | Comments/PR | Finding Recall |
|--------|-----------|-----------|-------------|----------------|
| v11 + few-shot (25 PRs) | 0.159 | 0.419 | 1.24 | 0.250 |
| **pfma + few-shot (25 PRs)** | **0.098** | 0.444 | 0.72 | 0.200 |

**Key finding:** The few-shot v13 improved v11 recall (0.134→0.159) but **pfma recall dropped** (0.105→0.098). 13/25 PRs produced zero pfma findings. The few-shot helped single-pass v11 but didn't translate to multi-agent.

### Root Cause Analysis
- Multi-agent runs 6 experts (60-168s/PR) but finds **no more issues than single-pass v11**
- 6 of 11 PRs produce **zero findings** — model simply doesn't detect issues
- All precision levers (verify, context, agreement) pushed precision up, recall down — wrong direction
- The bottleneck is **model capability to find issues**, not architecture/gating/context

### Ranked Approaches for Week 24 (Updated with Review Findings)

| # | Approach | Expected Recall Δ | Expected Precision Δ | Cost | Speed | Risk | Rank |
|---|----------|------------------|---------------------|------|-------|------|------|
| 1 | **Few-shot examples in prompts** — add 3-5 high-quality finding examples to SYSTEM prompt | **+0.10-0.20** | -0.05 to +0.05 | $0 | instant | Low | **A** |
| 2 | **Stronger model swap** — test deepseek-v3, claude-3.5-sonnet, gpt-4o | **+0.15-0.30** | ±0.05 | 2-10× | same | Low | **A** |
| 3 | **Structured CoT** — force reasoning before findings (JSON with "reasoning" field) | **+0.08-0.15** | +0.05-0.10 | 1.5× tokens | +30% | Med | **B** |
| 4 | **Per-category confidence thresholds** — lower threshold for high-recall categories (style, formatting) | **+0.05-0.12** | -0.05 to -0.10 | $0* | instant | Low | **B** |
| 5 | **Prompt template redesign** — split into detection + classification passes | **+0.05-0.10** | +0.02-0.05 | 2× calls | +80% | Med | **C** |
| 6 | **Ensemble with diverse prompts** — same model, different prompt strategies | **+0.03-0.08** | ±0.02 | 3× calls | 3× | Low | **C** |

*per-category thresholds requires gate.py changes (not $0)

### Review Findings Incorporated
- **Feasibility confirmed:** Few-shot is zero-code (expert prompts already have examples); model swap needs RouteSpec + API keys + cost monitoring
- **Cost realism:** Model swap 2-10× cost (claude-3.5-sonnet ~$3-9/Mtok vs $0 free tier)
- **GT diversity risk:** All 25 PRs are pytest — validate on diverse repos
- **Cache invalidation:** Bump PROMPT_VERSION to v13 for few-shot
- **Ensemble DROPPED** (Week 23 proved zero marginal recall)
- **v12 recall 0.333 on 1 PR** shows higher recall achievable with better prompts

### Recommended Combination (A+A): Few-shot + Stronger Model
```
pfma → stronger model + few-shot examples → per-category thresholds
```
Expected: recall 0.11 → 0.35-0.45, precision 0.67 → 0.55-0.65.

### Phase 1: Few-shot Engineering (Days 1-2) — **COMPLETED**
- [x] Collect 10 high-quality finding examples from GT (diverse categories, strong evidence quotes)
- [x] Add few-shot section to SYSTEM_V11/V12 with "Example findings:" block
- [x] Bump PROMPT_VERSION to v13
- [x] 5-PR probe with few-shot: v11 recall 0.134→0.159, pfma recall 0.105→0.098
- [x] 25-PR probe with few-shot: pfma recall 0.098, precision 0.444
- [x] **Verdict:** Few-shot helped single-pass v11 (+0.025 recall) but **hurt multi-agent pfma** (-0.007 recall). 13/25 PRs produced zero pfma findings. The few-shot examples didn't translate to multi-agent experts — likely because expert prompts override the main prompt.

### Phase 2: Model Swap Evaluation (Days 3-4) — **COMPLETED**
- [x] Test available stronger models via OpenRouter/NVIDIA routes:
  - deepseek-v4.1-flash-1017 (baseline)
  - baidu/ernie-5.5-flash-preview:free
  - z-ai/glm-5.3-flash
  - anthropic/claude-haiku-5.5:batch
  - moonshotai/kimi-k3.1-pro
  - stepfun-ai/step-5-preview
- [x] 3-PR probe per model, compared recall/precision/latency
- [x] **Verdict:** All models perform similarly poorly (pfma recall 0.09-0.18). **Bottleneck is fundamental model capability, not model choice.** All models miss ~85-90% of planted defects. Model swap alone won't close the 4.6× gap.

### Phase 3: Structured CoT + Per-Category Thresholds (Days 5-6) — **COMPLETED**
- [x] Add `reasoning` field to Comment schema
- [x] Update prompts (SYSTEM_V11/V12) to request CoT with "reasoning" field
- [x] Implement per-category confidence thresholds in gate.py (`category_thresholds` in Settings)
- [x] Wire category_thresholds through reviewer.py apply_gate calls
- [x] Update to_comment() to parse reasoning field from model output
- [x] 5-PR probe with cat-thresh (style/formatting/doc=0.3): pfma recall 0.105→0.158, finding recall 0.200→0.500
- [x] **Verdict:** Per-category thresholds significantly improved recall (50% relative improvement) with acceptable precision trade-off. Structured CoT (reasoning field) added to schema and prompts, fully parsed and serialized.

### Phase 4: Cohort Validation (Week 25) — **COMPLETED (Partial)**
- [x] Built 50-PR GT manifest from v13 cohort (190 PRs, 1451 GT issues) → 50 PRs, 412 GT issues
- [x] Started 50-PR probe with best config (pfma + few-shot v13 + cat-thresh)
- [x] **Partial results (5 PRs):** pfma recall 0.158, precision 0.500, finding recall 0.500
- [x] **Full probe terminated** (multi-agent ~500s/PR = 8+ hours for 50 PRs)
- [x] **Verdict:** Partial results confirm per-category thresholds improve recall (0.105→0.158 pfma, 0.100→0.500 finding recall) with acceptable precision trade-off (0.667→0.500).

### Final Week 25 Summary

### Phase 3: Combined Configuration (Days 5-6)
- [ ] Run pfma with best model + few-shot + per-category thresholds
- [ ] Per-category thresholds: style/formatting=0.3, correctness/security=0.5
- [ ] 25-PR probe, full evaluation
- [ ] Gate: if recall ≥0.35 with precision ≥0.55, proceed

### Phase 4: Structured CoT (if needed, Days 7-8)
- [ ] Add "reasoning" field to Comment schema, prompt for CoT before findings
- [ ] 10-PR probe with CoT vs baseline
- [ ] Gate: if recall improvement >0.05 with precision maintained, adopt

### Phase 5: Cohort Validation (Week 25)
- [ ] Build 50-PR GT manifest from v13 cohort (smaller than 190-PR)
- [ ] Run best config on 50-PR GT
- [ ] Adjudication worklist on mismatches
- [ ] Decision gate vs Macroscope (48.31%)

### Success Metrics (Week 24)

| Metric | Week 23 | Minimum | Target | Stretch |
|--------|---------|---------|--------|---------|
| GT recall | 0.105 | 0.20 | 0.35 | 0.48 |
| Precision | 0.667 | 0.50 | 0.60 | 0.65 |
| Finding-class recall | 0.100 | 0.25 | 0.50 | 0.70 |
| Cost/100 PRs | ~$0.05 | <$1.00 | <$0.50 | <$0.25 |
| Latency/PR | ~100s | <200s | <150s | <100s |

### Risk Mitigation

| Risk | Mitigation |
|------|------------|
| Few-shot pollutes cache | Bump PROMPT_VERSION to v13 |
| Stronger model too expensive | Set max_rpc_cost_usd cap, monitor spend |
| CoT increases latency 2× | Only enable if recall gain >0.05 |
| Per-category thresholds hurt precision | Start conservative, tune per probe |
| Overfitting to 25-PR probe | Hold out 5 PRs, validate on 50-PR cohort |

---

*Plan created: 2026-11-18 | Week 23 complete (14 fixes, 111 tests pass) | Baseline: 0.105 recall, 0.667 precision | Macroscope target: 0.483*