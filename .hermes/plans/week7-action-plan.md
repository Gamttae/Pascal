# Week 7 action plan — combine verification + best tier + evidence-quote prompt v7

## Current state
- **Week 6 Arm V** (verification pass, glm-5.3-flash): tp_rate +5.6pp (0.661→0.717), noise_rate -16.7pp (0.242→0.075). Volume maintained (148 comments). Cost low.
- **Week 6 Arm M** failed volume floors (deepseek not viable).
- **Pair audit issue**: Worklist has `issue_id`, but auditors omitted it. Multiple fix attempts failed.
- **Week 7 v1** (strict v7 + verify, glm-5.3-flash): 126/200 complete, 40 comments — **volume gates FAIL** (33 weak vs 60 req). Old strict v7 evidence_quote over-filtered.
- **Fix deployed**: v7 evidence_quote relaxed from mandatory to optional in `engine/reviewer.py` (tests pass).
- **Week 7 v2 IN PROGRESS** (relaxed v7 + verify, glm-5.3-flash): Fresh run on full 200-PR cohort, new experiment ID `week7-verify-v7-glm53flash-v2`, new spend cap `week7-improvement-campaign-v2`.

## Goal
Improve recall and precision while keeping noise and cost in check. Combine approaches. Follow review→fix loop, execute to completion, repeat until on par or exceeds Macroscope benchmarks.

## Macroscope targets
- blind noise < 0.10
- true precision ≥ 0.90 
- corpus recall ≥ 0.15

## Actions (ranked)
1. **Complete Week 7 v2 run** (P0): Wait for 200-PR cohort to finish with relaxed v7 + verify.
2. **Evaluate volume gates**: If ≥ 60 weak comments and ≥ 25 weak-A PRs, proceed to adjudication.
3. **Blind adjudication** (P1): Generate blind worklist (no pair audit), run exhaustive judges, validate, ingest.
4. **Evaluate gates**: If true precision ≥ 0.85 AND noise ≤ 0.163 AND volume floors pass, advance to Week 8.
5. **Iterate**: If gates fail, rank fixes and run through review/fix loop.

## Execution status
- [x] Week 6 Arm V analyzed (tp_rate 0.717, noise 0.075)
- [x] v7 evidence_quote relaxed (optional validation, tests pass)
- [x] Week 7 v1 analyzed (40 comments, volume FAIL — root cause: over-filtering)
- [x] Week 7 v2 launched (relaxed v7 + verify, 200 PRs, new experiment/spend cap)
- [ ] **WAITING**: Week 7 v2 cohort completion
- [ ] Merge results → validate serving → ingest complete cohort
- [ ] Generate blind worklist (no matched-audit-path)
- [ ] Run blind adjudication
- [ ] Validate verdicts & ingest
- [ ] Run gates for Week 7 v2
- [ ] Decision: advance to Week 8 or iterate