# Week 9 Audit Improvement Plan (DeepSeek v1)

## Current state (Week 8)
- **Blind adjudication**: 47 comments → TP 27, Hedge 14, Noise 6 (Precision ≈ 57%).
- **Matched‑pair audit**: 114 pairs → Same 23, Different 91 (Agreement ≈ 20%).
- Noise is modest (≈ 13% of blind comments) but recall (TP) could be higher and hedges reduced.

## Goals for Week 9
1. **Increase recall** – capture more true defects (TP) that were missed or marked hedge.
2. **Improve precision** – reduce noisy/unsupported comments.
3. **Control cost & runtime** – stay within budget and not dramatically increase execution time.

## Strategy catalogue
| # | Approach | Expected impact on recall | Expected impact on precision | Cost (compute / API) | Implementation effort | Speed impact |
|---|----------|---------------------------|------------------------------|----------------------|----------------------|--------------|
| A | **Lower confidence threshold** for engine comment generation (e.g., from 0.55 to 0.4). | ↑ (more defects surfaced) | ↓ (more noise) | Low (no extra API calls) | Minimal (config change) | No change |
| B | **Add a second LLM (ensemble)** – run DeepSeek v1 + a complementary model (e.g., Llama‑3.1‑70B) and union their comments. | ↑ (different failure modes) | ↔/↓ (depends on ensemble filter) | Medium (extra model usage) | Moderate (script changes) | +10‑15 % runtime |
| C | **Post‑filter with static analysis** – run a fast linter/AST check on each comment’s claim; drop those that conflict with known patterns. | ↔ (filters noise) | ↑ (remove obvious false claims) | Low (linters are cheap) | Low (add a filter step) | Negligible |
| D | **Dynamic threshold per‑repo** – learn repo‑specific confidence calibration from prior weeks (e.g., high‑quality repos keep 0.55, noisy repos raise to 0.7). | ↑ (tailored recall) | ↑ (reduces repo‑specific noise) | Low (metadata lookup) | Moderate (calibration data) | No change |
| E | **Human‑in‑the‑loop for hedges** – surface hedge‑marked comments to a quick reviewer (via GitHub review comment) before final verdict. | ↔ (doesn’t affect TP) | ↑ (hedge resolved to TP or noise) | Low‑Medium (human time) | High (review workflow) | Adds latency (review turn‑around) |
| F | **Incremental training / fine‑tuning** – fine‑tune DeepSeek on the week‑7/8 matched‑pair ground‑truth to better align with real defects. | ↑ (model learns true patterns) | ↑ (fewer false positives) | High (GPU time, data prep) | High (training pipeline) | Significant (training time) |
| G | **Increase shard size** – process larger shards to reduce overhead, allowing more time for deeper analysis per comment. | ↔ (no direct recall change) | ↑ (more context for verification) | Low (same API calls) | Low (adjust config) | Slightly faster overall |

## Ranking (by overall benefit / cost balance)
1. **C – Static‑analysis post‑filter** – cheap, immediate precision boost, minimal cost.
2. **D – Repo‑specific thresholds** – leverages existing data, modest effort, improves both recall and precision.
3. **A – Lower confidence threshold** – easy to try; monitor noise rise.
4. **B – Ensemble** – good recall lift but adds compute cost; keep as secondary.
5. **G – Larger shards** – operational tweak, low risk.
6. **E – Human‑in‑the‑loop** – high quality but adds latency; schedule for high‑impact hedges only.
7. **F – Fine‑tuning** – highest potential but costly; plan as long‑term project.

## Week 9 concrete actions
1. **Implement static‑analysis filter (C)**:
   - Run `ruff` / `flake8` / language‑specific linters on the files referenced by each comment.
   - If the linter reports a contradictory rule (e.g., “unused import” where comment claims a missing import), mark as *noise* automatically.
   - **Guard**: If a linter fails to run on a file, treat the comment as *hedge* (conservative).
2. **Add repo‑specific confidence calibration (D)**:
   - Compute per‑repo average confidence from Week 8 judgments.
   - Set a per‑repo cutoff at the 75th‑percentile of that distribution.
   - **Fallback**: If a repo has < 10 historical comments, use the global threshold (0.55).
3. **Lower DeepSeek confidence cutoff to 0.45 for low‑risk repos (A)** – apply only to repos with historically low noise (< 10 %).
   - **Ceiling**: Stop applying the lower threshold if overall noise exceeds 15 % of comments.
4. **Increase shard size from 12 to 20 (G)** – modify `scripts/adjudicate_worklist.py` `--shard-size` flag.
5. **Run a pilot ensemble for one high‑traffic repo (B)** – pick `apache/airflow`; compare union of DeepSeek and Llama‑3.1 comments.
6. **Collect metrics** after the run: TP, hedge, noise, API spend.
   - **Budget cap**: Keep total API spend ≤ $100 for the Week 9 audit; if exceeded, halt and review.
7. **Review loop**:
   - Open a PR with the updated pipeline (local commit with plan) and attach the metric summary.
   - Iterate until no findings (e.g., linter false positives, threshold mis‑config).
8. **Execute the full Week 9 audit** once the review passes.
9. **Rollback plan**: If any change causes precision to drop below 50 % or noise above 20 %, revert to Week 8 settings for the affected repo/approach.

## Follow‑up for future weeks
- If static‑analysis filter shows > 10 % noise reduction, keep permanently.
- If repo‑specific thresholds improve precision > 5 % without hurting recall, lock them.
- If ensemble yields > 8 % TP gain for a repo, consider scaling to other repos (cost‑aware).
- Schedule fine‑tuning (F) after achieving stable baseline (≈ 80 % precision, ≥ 70 % recall).

---
**Next step**: commit this plan as `.hermes/plans/week9-plan.md`, run the review process, address any reviewer comments, then launch the Week 9 audit pipeline with the new settings.
