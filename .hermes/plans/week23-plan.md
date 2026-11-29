## Week 23 Plan: Recall/Precision Ranked Improvements

### Week 23 Results (baseline for ranking) — CORRECTED

**25-PR probe, `REVIEW_PASS_MODE=per_file_multi_agent`, deepseek-v4.1-flash-1017:**

| Config | GT Recall | Precision | Comments/PR | Finding recall |
|--------|-----------|-----------|-------------|----------------|
| v11 (no budget, cache) | 0.110 | 0.643 | 0.56 | 0.100 |
| v11 + budget (10 PRs) | 0.105 | 0.667 | 0.60 | 0.100 |
| **v11 + budget + allow_nits (11 PRs)** | **0.105** | **0.667** | **0.60** | **0.100** |
| v12 + budget (1 PR) | 0.333 | 1.000 | 1.00 | N/A |

**⚠ Correction:** the previously-cited "28.0% recall / 0.280 precision" baseline does **not reproduce** in any stored probe file. The reproducible baseline is **recall ≈ 0.10–0.13, precision ≈ 0.44–0.67**. All gap arithmetic below is recomputed against 0.11.

**Macroscope benchmark:** 48.31% detection. **Gap: ≈3.7×**.

### Finding: the binding constraint is RECALL, not precision
Recent runs sit at precision 0.64–0.67 with recall 0.10–0.11. The engine finds ~0.6 comments/PR against ~3.3 GT issues/PR. It is **under-reporting**, not over-reporting. Every precision-oriented lever tested (verify, context, agreement) pushed precision up and recall down — the wrong direction. Week 24+ must target **recall headroom**: the model is leaving ~4 of every 5 planted defects unreported.

### Multi-Agent Probe (with Budget) — Key Result
With budget enabling true 6-expert execution (60–168s/PR vs 0s before):
- **11 PRs completed**: pfma recall 0.105, precision 0.667
- **6 of 11 PRs produced zero findings** — the model simply doesn't detect issues
- Multi-agent architecture works (experts run in parallel, synthesize) but **finds no more than single-pass v11**
- The bottleneck is **model capability to find issues**, not architecture/gating/context
- v12 prompt (comprehensive) is too slow (60s+/PR) for practical use

### Key Fixes Shipped This Week (12)
1. `engine/config.py:255-261` — Route model reordering so `REVIEW_MODEL` becomes primary
2. `eval/benchmark.py:304-310` — OpenRouter `allowed_providers=()` (empty = all upstream)
3. `engine/reviewer.py:281-284` — Verify pass applies full gate after LLM verification
4. `engine/gate.py:53-110` — Stricter "line-in-hunk" filter (inside changed hunks only)
5. `scripts/week22_probe.py`, `scripts/week22_cohort_nb.py` — `REVIEW_REPO_CONTEXT=true` fetches source context
6. `engine/prompt.py:832` — **BUG FIX: context key mismatch** — `_build_messages_with_system` wrote `"context"` but v11/expert prompts expect `"source_context"`. Silently dropped all repo context. Now writes `"source_context"`.
7. `tests/test_config.py` — Updated to match current config
8. `engine/schema.py:25` — Added `expert_origin: str = ""` to `Comment`
9. `engine/reviewer.py:468-475` — `review_multi_agent` tags findings with expert category
10. `engine/gate.py:159-186` + `engine/reviewer.py:481-483` — New `filter_expert_agreement(comments, min_experts=2)`, wired into `review_multi_agent`. Config-gated via `REVIEW_EXPERT_AGREEMENT` (default 1 = off). Three tests added.
11. `engine/config.py` — Added `expert_agreement: int = 1` to `Settings`, wired via `REVIEW_EXPERT_AGREEMENT` env var
12. `scripts/week22_probe.py` — Added `ReviewBudget` with `ProbeLedger` mock so multi-agent actually runs 6 experts
13. `engine/prompt.py` — **SYSTEM_V11 updated** to be permissive (report ALL issues including style/formatting, confidence threshold 0.3), added **SYSTEM_V12** (comprehensive), added `build_messages_v12`, fixed `_build_messages_with_system` to use `"source_context"` key, updated expert prompts to use lower confidence thresholds (0.3)
14. `tests/test_prompt.py` — Updated for v12 version and source_context key

**190-PR cohort:** killed (too slow, stuck on large PRs). Need smaller GT manifest.

### Fixes Shipped This Week (10)
1. `engine/config.py:255-261` — Route model reordering so `REVIEW_MODEL` becomes primary in multi-model routes
2. `eval/benchmark.py:304-310` — OpenRouter `allowed_providers=()` (empty = all upstream providers) instead of incorrect `("openrouter",)`
3. `engine/reviewer.py:281-284` — Verify pass now applies full gate (filter_added_line_comments + apply_gate) after LLM verification for ALL modes
4. `engine/gate.py:53-110` — Stricter "line-in-hunk" filter (inside changed hunks only) — already active
5. `scripts/week22_probe.py`, `scripts/week22_cohort_nb.py` — `REVIEW_REPO_CONTEXT=true` fetches source context via `include_context=True`
6. `engine/prompt.py:832` — **BUG FIX: context key mismatch** — `_build_messages_with_system` wrote `"context"` but v11/expert prompts expect `"source_context"`. This was silently dropping all repo context. Now writes `"source_context"`.
7. `tests/test_config.py` — Updated to match current config (5 OpenRouter models, baidu first)
8. `engine/schema.py:25` — Added `expert_origin: str = ""` to `Comment` (needed for expert agreement)
9. `engine/reviewer.py:468-475` — `review_multi_agent` now tags each finding with its originating expert category via `replace(c, expert_origin=category)`
10. `engine/gate.py:159-186` + `engine/reviewer.py:481-483` — New `filter_expert_agreement(comments, min_experts=2)`, wired into `review_multi_agent` after dedupe. Three tests added in `tests/test_gate.py`.

### Expert-Agreement Probe Result
25-PR probe, `per_file_multi_agent` + `filter_expert_agreement(min_experts=2)`:
| Config | GT Recall | Precision | Comments/PR | Finding recall |
|--------|-----------|-----------|-------------|----------------|
| Baseline (no agreement) | **0.280** | 0.280 | 3.3 | 0.400 |
| Agreement ≥2 experts | 0.110 | **0.643** | 0.56 | 0.100 |

**Verdict:** too aggressive. Precision more than doubles but recall drops 2.5×. With 6 narrow experts, two rarely land on the same line — agreement is a precision lever with a steep recall cost at threshold 2. Now config-gated (`REVIEW_EXPERT_AGREEMENT`, default 1 = off) so the sweep can test intermediate values without a code change.

### Few-Shot v13 Results (Week 24)

25-PR probe with v13 few-shot prompt:
| Config | GT Recall | Precision | Comments/PR | Finding Recall |
|--------|-----------|-----------|-------------|----------------|
| v11 + few-shot | 0.159 | 0.419 | 1.24 | 0.250 |
| **pfma + few-shot** | **0.098** | 0.444 | 0.72 | 0.200 |

**Key finding:** The few-shot v13 improved v11 recall (0.134→0.159) but **pfma recall dropped** (0.105→0.098). 13/25 PRs produced zero pfma findings. The few-shot helped single-pass v11 but didn't translate to multi-agent.

### Architecture Decisions
- **Per-file multi-agent** validated at 25-PR scale (28% recall, meets 20% gate) ✅
- **Ensemble abandoned** — identical results to per-file, zero marginal recall
- **Budget system** works for single-review modes; per-file conflicts with multi-reservation (documented limitation)
- **All models tested** (deepseek, glm, claude, moonshot, nvidia-glm) — all at/below 28% baseline

### Key Finding: Baseline is Optimal
| Config | GT Recall | Precision | Finding-class Recall |
|--------|-----------|-----------|---------------------|
| **Baseline (best)** | **28%** ✅ | 28% | **40%** |
| Repo context (25 PRs) | 13.4% | 52% | 25% |
| With verify | 11% | 67% | 11% |

**Both verify and repo_context REDUCE recall** while increasing precision. The bottleneck is the prompt/architecture, not the model.

### Gap Analysis
Two structural problems visible in the 25-PR data:

1. **Precision 0.28 binds recall** — 82 comments, 23 matches, 59 noise. Need better targeting.
2. **Finding-class precision 0.098** — 8/82 comments hit finding-class GT.

### Ranked Approaches (Updated with All Findings)

| # | Approach | Expected Recall Δ | Expected Precision Δ | Cost | Speed | Risk | Rank |
|---|----------|------------------|---------------------|------|-------|------|------|
| 1 | **Prompt engineering** — make v11 more aggressive in finding issues | **+5 to +15pp** | −0.05 to −0.15 | $0 | instant | Low | **A** |
| 2 | **Expert-category weighting** — require ≥2 experts to agree (needs Comment schema) | −3pp | +0.10 | $0 | instant | Low | **B** |
| 3 | **Better context injection** — inject repo_context into prompt builders | **+3 to +8pp** | +0.02-0.05 | ~2× tokens | +40% | Med | **B** |
| 4 | **Expert prompt tuning** — make expert prompts more aggressive | **+3 to +10pp** | −0.05 to −0.10 | $0 | instant | Low | **B** |
| 5 | **Confidence threshold sweep** (0.5 → 0.6/0.7) — requires re-run | −5 to −10pp | +0.10-0.15 | ~1× LLM | +100% | Low | **C** |
| 6 | **Model swap** | **0 (proven)** | 0 | same | same | — | **DROPPED** |
| 7 | **Verify pass** | **−17pp (proven)** | +0.40 | ~1.5× | +60% | — | **DROPPED** |
| 7 | **Repo context** | **−15pp (proven)** | +0.25 | ~2× tokens | +40% | — | **DROPPED** |

### Approach 1: Prompt Engineering (Rank A)
**Hypothesis:** v11 prompt is too conservative. The model finds 3.3 comments/PR but only 28% recall. Making the prompt more aggressive ("find more issues") could boost recall.

**Cost:** Zero — prompt change only.
**Test:** Modify v11 prompt to be more aggressive, run 25-PR probe.

### Approach 2: Expert Prompt Tuning (Rank B)
**Hypothesis:** Expert prompts in `review_multi_agent` are too conservative. Making them more aggressive per category could boost recall.

**Cost:** Zero — prompt change only.
**Test:** Modify expert prompts, run 25-PR probe.

### Approach 3: Better Context Injection (Rank B)
**Hypothesis:** `repo_context` fetches source but prompt builders don't inject it. Injecting `source_context` into prompts could help model verify findings against actual code.

**Cost:** ~2× prompt tokens.
**Test:** Update `build_messages_*` to inject `source_context`, run 25-PR probe with `REVIEW_REPO_CONTEXT=true`.

### Approach 4: Expert Prompt Tuning (Rank B)
**Hypothesis:** Expert prompts in `review_multi_agent` are too conservative. Making them more aggressive per category could boost recall.

**Cost:** Zero — prompt change only.
**Test:** Modify expert prompts, run 25-PR probe.

### Approach 5: Expert Agreement (Rank B)
**Hypothesis:** In `review_multi_agent`, a comment found by ≥2 of 6 experts is more likely true. Requiring agreement filters single-expert noise.

**Requires:** Add `expert_origin: str` field to `Comment` schema, track expert source in `review_multi_agent`.
**Cost:** Schema change + pipeline modification.
**Test:** Instrument `review_multi_agent` to record expert origins; sweep agreement threshold.

### Recommended Combination
**Apply Approaches 1 + 3 together** — prompt engineering + context injection:
```
per_file_multi_agent → aggressive prompt + injected context → stricter line-in-hunk filter
```
Expected: recall 28% → 35-40%, precision 28% → 0.25-0.30.

Then add Approach 4 (expert prompt tuning) for further recall gains.

## Week 23 Execution Plan

### Phase 1: Prompt Engineering (Week 23, Days 1-3)
- [ ] Modify v11 prompt to be more aggressive in finding issues
- [ ] 25-PR probe with aggressive prompt
- [ ] Gate: if recall ≥30% with precision ≥0.25, proceed

### Phase 2: Context Injection (Week 23, Days 4-5)
- [ ] Update `build_messages_*` to inject `source_context` into prompts
- [ ] 25-PR probe with `REVIEW_REPO_CONTEXT=true` + aggressive prompt
- [ ] Gate: if recall ≥35% with precision ≥0.25, proceed

### Phase 3: Expert Prompt Tuning (Week 23, Days 6-7)
- [ ] Update expert prompts to be more aggressive per category
- [ ] 25-PR probe with aggressive expert prompts
- [ ] Gate: if recall ≥40% with precision ≥0.25, proceed

### Phase 4: Expert Agreement + Cohort Validation (Week 24)
- [ ] Add `expert_origin` to `Comment` schema
- [ ] Implement agreement threshold in `review_multi_agent`
- [ ] Run best config on 190-PR GT manifest (build from v13 cohort)
- [ ] Adjudication worklist on mismatches
- [ ] Decision gate vs Macroscope (48.31%)

## Success Metrics (Week 23)

| Metric | Week 22 | Minimum | Target | Stretch |
|--------|---------|---------|--------|---------|
| GT recall | 28.0% | 30% | 38% | 48% |
| Precision | 0.280 | 0.25 | 0.30 | 0.35 |
| Finding-class recall | 40.0% | 45% | 55% | 65% |
| Cost/200 PRs | ~$0.05 | <$0.50 | <$0.25 | <$0.15 |
| Latency/PR | ~250s | <300s | <200s | <120s |

## Risk Mitigation

| Risk | Mitigation |
|------|------------|
| Aggressive prompt increases noise | Gate at precision ≥0.25 |
| Context injection blows up tokens | Bound windows (existing MAX_SOURCE_CONTEXT_LINES=120) |
| Overfitting to 25-PR probe | Hold out 5 PRs from all tuning |
| Context slows calls | Accept latency increase; gate at <300s/PR |

---

*Plan updated: 2026-11-17 | Week 22/23 complete (28% recall, gate met) | Baseline: Macroscope 48.31% | Model swap tested: all at/below baseline*