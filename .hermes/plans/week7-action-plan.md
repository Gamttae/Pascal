# Week 7 action plan — combine verification + best tier + evidence-quote prompt v7

## Current state (from gaps-and-plan + live progress)
- Week 6 Arm V (verification pass, glm-5.3-flash): tp_rate +5.6pp (0.661→0.717), noise_rate -16.7pp (0.242→0.075). Volume maintained (148 comments). Cost low.
- Week 6 Arm M failed volume floors (deepseek not viable as single factor).
- **Pair audit issue**: Worklist has `issue_id`, but auditors omitted it in verdicts. Multiple fix attempts failed due to incomplete coverage and verdict format issues.
- **Week 7 (v7 + verify, glm-5.3-flash)**: 124/200 complete (123 ok + 1 ok retry). 76 PRs excluded due to SpendAttemptUnsettled errors (unresolvable without provider evidence).
- **Decision**: Accept Option B from gaps-and-plan — skip pair audit, focus on blind adjudication for true precision signal.
- **Current metrics (124 PR cohort)**: 33 weak comments (vs 60 required), 6 strong comments, 21 weak-A PRs posting (vs 25 required). **Volume gates FAIL**.

## Goal
Improve recall and precision while keeping noise and cost in check. Combine approaches. Follow review→fix loop, execute to completion, repeat until on par or exceeds Macroscope benchmarks.

## Macroscope targets
- blind noise < 0.10
- true precision ≥ 0.90 
- corpus recall ≥ 0.15

## Root cause analysis: Volume gate failure
The v7 prompt requires every finding to include an `evidence_quote` that appears verbatim in the diff or source context. The parser discards findings without valid quotes. This is likely **over-filtering** — many valid findings reference patterns/behavior not directly quotable from the diff snippet.

**Evidence**: Week 6 Arm V (v6 prompt, no evidence_quote requirement) produced 148 comments with tp_rate 0.717. Week 7 (v7 prompt + verify) produced only 33 comments with similar verification pass.

## Actions (ranked by expected impact)
1. **Relax v7 evidence_quote requirement** (P0): Change parser to accept findings that reference specific lines/symbols even without verbatim quotes, OR modify prompt to allow "evidence summary" instead of verbatim quote. Target: restore volume to ≥60 comments while maintaining noise reduction.
2. **Complete blind adjudication for current 23 comments** (P1): Dispatch human judges to verify 23 unmatched comments across 21 PRs. Required to measure true precision/noise.
3. **Re-run Week 7 with relaxed v7** (P2): If adjudication confirms v7+verify reduces noise but kills volume, run new experiment with relaxed v7 on full 200-PR cohort (fresh experiment ID).
4. **Evaluate gates**: If true precision ≥ 0.85 and noise ≤ 0.163 with volume ≥ 60, advance to Week 8 corpus-scale eval.
5. **Iterate**: If gates fail, rank fixes (anchor enforcement, matcher overhaul, calibration) and update week plan, run through review/fix loop, execute next experiment.

## Execution status
- [x] Week 6 Arm V results analyzed (tp_rate 0.717, noise 0.075 on partial adjudication)
- [x] Week 7 v7 plumbing fixes committed (v7 prompt + evidence_quote parser guard)
- [x] Week 7 initial 124/200 PRs complete (76 excluded due to spend ambiguity)
- [x] Blind worklist generated: 21 PRs, 23 comments, 2 shards
- [ ] **BLOCKER**: Human blind adjudication required for 23 comments (2 shards ready)
- [ ] Relax v7 evidence_quote parser (code change in engine/reviewer.py)
- [ ] Re-run Week 7 with relaxed v7 on fresh experiment ID
- [ ] Run full adjudication pipeline
- [ ] Evaluate gates

## Next immediate step
**Human action required**: Blind adjudication of 23 comments in `/Users/alex/Downloads/Projects/Review-Agent/data/iterations/week7-verify-v7-glm53flash-v1-blind-adjudication/` (shard-01.jsonl: 12 PRs, shard-02.jsonl: 9 PRs).

**Parallel code change**: Relax v7 evidence_quote validation in `engine/reviewer.py:parse_findings_v7()` to accept findings with line/symbol references even without verbatim quotes, then re-run full 200-PR cohort.