# Week 7 action plan — combine verification + best tier + evidence-quote prompt v7

## Current state (from gaps-and-plan)
- Week 6 Arm V (verification pass, glm-5.3-flash): tp_rate +5.6pp (0.661→0.717), noise_rate -16.7pp (0.242→0.075). Volume maintained (148 comments). Cost low.
- Week 6 Arm M failed volume floors (deepseek not viable as single factor).
- Pair audit blocked by issue_id mismatch in verdicts (worklist has issue_id, auditors omitted it). 
- Week 7 partial run (v7 + verify) in progress on glm-5.3-flash.

## Goal
Improve recall and precision while keeping noise and cost in check. Combine approaches. Follow review→fix loop, execute to completion, repeat until on par or exceeds Macroscope benchmarks.

## Macroscope targets
- blind noise < 0.10
- true precision ≥ 0.90  
- corpus recall ≥ 0.15

## Actions (ranked)
1. **Fix pair audit protocol issue** (P0): The pair auditors' verdicts must include `issue_id` matching worklist. Regenerate pair audit worklist if needed and ensure validators pass. The brief already says include issue_id; need to ensure compliance.
2. **Continue/combine Week 7 run** with verification pass + evidence-quote prompt v7 on glm-5.3-flash (best tier by volume). v7 requires evidence_quote and parser discards findings without valid quotes - implemented.
3. **Complete adjudication** for Week 7 run, ingest verdicts, run gates.
4. **If gates pass targets**, advance to Week 8 corpus-scale eval. Otherwise iterate.

## Execution
1. Ensure pair audit validation can pass. If verdicts lack issue_id, regenerate worklist and/or fix verdict format.
2. Resume/completed Week 7 run (v7+verify, glm-5.3-flash). 
3. Run full adjudication pipeline.
4. Evaluate gates.
