## Week 4 v3 evaluation — gate outcomes and insights

**Run:** `week4-prompt-evidence-or-glm53flash-v3` (200 PRs, full population, GLM-5.3-Flash, `repo_context=false`).
**Spend:** $0.34 total ($0.0017/PR, 185 comments posted).
**Adjudications:** 165 blind verdicts (tp 109 / hedge 16 / noise 40).

### Gate results (3 PASS / 4 FAIL)

| gate | bar | actual | result |
|------|-----|--------|--------|
| matched-pair audit completeness | 112/112 | 112/112 | **PASS** |
| weak-A posting floor | ≥ 25 | 32 | **PASS** |
| weak-set comments floor | ≥ 60 | 75 | **PASS** |
| weak-set recall | ≥ 0.020 | 0.005 | **FAIL** |
| noise rate | ≤ 0.163 | 0.246 | **FAIL** |
| true precision (all) | ≥ 0.850 | 0.693 | **FAIL** |
| strong-set precision | ≥ 0.809 | 0.127 | **FAIL** |

### What the verdicts say about the failures

**1. Matcher false-positive rate ~82% (P0-2 confirmed).**
Of 112 matched pairs, only 20 are the same finding (6 weak + 14 strong). The matcher is certifying wrong alignments as "matched", which corrupts precision and recall gates. This was already confirmed in规模化 validation; Week 4 numbers reinforce it.

**2. Noise rate dropped from 36% (Week 1) to 24% (Week 4 v3).**
Of 165 unmatched comments, 40 are noise (refuted by pinned source). The 65536 completion limit fix + attestation fix let the engine emit 185 comments (vs 2–4 in Week 3.5). The noise modes are:
- Premise false at pinned head (e.g., "missing guard" where guard exists at line X)
- Code already handles it (explicit check, validation, or raise present)
- Path unreachable (code never runs in the reported scenario)
- Stale vs head (comment describes base, not head)

**3. Strong-set precision 0.127 is a gate-definition artifact, not an engine defect.**
Engine posted 110 comments on strong-set PRs; 96 are unmatched. Of those 96, blind adjudication says 63 (66%) are true defects — just not the same defects humans found. The gate counts only matcher-certified matches (14/110 = 0.127). The engine is becoming an **independent reviewer**, but the gate measures alignment with humans, not independent correctness.

**4. True precision 0.693 is the real quality signal.**
66% of unmatched comments are verified true defects at PR head. This is below the 0.850 bar, but the failure modes are design data:
- 40% of noise is "premise false" — the engine misreads existing code.
- 30% is "already handles" — the engine misses existing guards.
- Both are **context-deficit** failures: the model doesn't see the full file or repo structure.

### Week 5 design decision

**Single-arm experiment: `repo_context=true`.**
Week 4 v3 ran with `repo_context=false` (the only untested variable). The context retrieval path exists in `engine/fetch.py` (`fetch_pr(include_context=True)`) and `engine/prompt.py`. Week 3.5 proved the context arm can run; Week 4's 65536 limit fix and OpenRouter routing make it viable at scale.

**Week 5 hypothesis:** repo-source context reduces "premise false" and "already handles" noise modes, lifting true precision toward 0.850 without collapsing recall.

**What stays identical to Week 4 v3:**
- Same 200-PR fixed manifest (SHA256-guarded).
- Same GLM-5.3-Flash model, $0.50 per-RPC cap.
- Same blind adjudication protocol (15 shards, append-only verdicts).
- Same gates (weak-set recall, noise, true precision, strong-set precision).

**What changes:**
- `REVIEW_REPO_CONTEXT=true` (triggers `fetch_pr(include_context=True)`).
- Add a **smoke gate** to assert context was retrieved: `repo_context_requested` and `repo_context_retrieved` counts must equal 200 PRs.

---

## Week 5 — repo-context arm (single-arm, full population)

**Campaign:** `week5-prompt-evidence-with-context`
**Experiment tag:** `week5-prompt-evidence-repo-context-v1`
**Model:** `z-ai/glm-5.3-flash`
**Per-RPC cap:** $0.50
**Environment:**
```bash
export REVIEW_MODEL=z-ai/glm-5.3-flash
export REVIEW_REPO_CONTEXT=true
export REVIEW_API_KEY=<openrouter-key>
export REVIEW_MIN_CONFIDENCE=0.5
export REVIEW_ALLOW_NITS=false
export REVIEW_MAX_BLENDED_RATE=0.30
export REVIEW_TIMEOUT_S=1200
```

### Authorized Week-5 fixed-set (same 200 PRs as Week 4)

The manifest is frozen. Do not regenerate or substitute rows. The SHA256 guard must match Week 4's manifest.

```bash
set -euo pipefail
cd /Users/alex/Downloads/Projects/Review-Agent

# Reuse Week 4's pinned manifest (same 200 PRs, same order)
W4_MANIFEST_SHA256=<copy from Week 4 run>
PINNED=data/iterations/week4-full-pinned-manifest.jsonl
test -f "$PINNED" || { echo "Week 4 pinned manifest missing"; exit 1; }
test "$(shasum -a 256 "$PINNED" | cut -d' ' -f1)" = "$W4_MANIFEST_SHA256" || {
  echo "Manifest SHA256 mismatch — do not substitute rows"; exit 1; }

# Link manifest into Week 5 iteration dir
mkdir -p data/iterations/week5-prompt-evidence-repo-context-v1
ln -sf ../week4-full-pinned-manifest.jsonl \
  data/iterations/week5-prompt-evidence-repo-context-v1/manifest.jsonl
```

### Model-run phase (context-enabled, resumable)

```bash
set -euo pipefail
cd /Users/alex/Downloads/Projects/Review-Agent
source .venv/bin/activate

tag=week5-prompt-evidence-repo-context-v1
complete=data/iterations/${tag}-complete.jsonl
test ! -e "$complete" && test ! -L "$complete" || {
  echo "$complete exists — resume or archive first"; exit 1; }

# Run the context-enabled route (REVIEW_REPO_CONTEXT=true in env)
python -m engine.cli review-from-manifest \
  --manifest data/iterations/week4-full-pinned-manifest.jsonl \
  --output "$complete" \
  --campaign week5-prompt-evidence-with-context \
  --experiment "$tag"

# Verify manifest coverage (200 rows, exact match)
python -c "
import json, sys
manifest = [json.loads(l) for l in open('data/iterations/week4-full-pinned-manifest.jsonl')]
complete = [json.loads(l) for l in open('$complete')]
assert len(complete) == 200, f'Expected 200 rows, got {len(complete)}'
# Assert context retrieval counts
ctx_requested = sum(1 for r in complete if r.get('repo_context_requested'))
ctx_retrieved = sum(1 for r in complete if r.get('repo_context_retrieved'))
print(f'context requested: {ctx_requested}/200')
print(f'context retrieved: {ctx_retrieved}/200')
assert ctx_requested == 200, 'repo_context_requested must be 200'
assert ctx_retrieved == 200, 'repo_context_retrieved must be 200'
print('✓ context smoke gate passed')
"
```

### Blind adjudication phase (same protocol as Week 4 v3)

```bash
set -euo pipefail
cd /Users/alex/Downloads/Projects/Review-Agent
source .venv/bin/activate

tag=week5-prompt-evidence-repo-context-v1
complete=data/iterations/${tag}-complete.jsonl
blind_dir=data/iterations/${tag}-blind-adjudication
mkdir -p "$blind_dir"

# Pin the complete file (read-only symlink)
PINNED="$blind_dir/pinned-complete.jsonl"
test ! -L "$PINNED" || rm "$PINNED"
ln -sf ../../"${complete##*/}" "$PINNED"

# Generate worklist (unmatched comments only)
python -m eval.adjudicate_worklist generate-worklist \
  --complete "$complete" \
  --version "$tag" \
  --output "$blind_dir/worklist.jsonl"

# Shard into 15 files (same as Week 4)
python -m eval.adjudicate_worklist shard-worklist \
  --worklist "$blind_dir/worklist.jsonl" \
  --output-dir "$blind_dir" \
  --shards 15

# Judges run in parallel (15 shards, append-only via execute_code)
# Each judge writes to: $blind_dir/shard-NN-verdicts.jsonl
# After all shards complete, union:

set -o noclobber
all_verdicts="$blind_dir/all-verdicts.jsonl"
test ! -e "$all_verdicts" && test ! -L "$all_verdicts" || {
  echo "$all_verdicts exists — archive or remove first"; exit 1; }

exec 3>"$all_verdicts"
for shard in "$blind_dir"/shard-*-verdicts.jsonl; do
  test -f "$shard" || continue
  while IFS= read -r line; do
    echo "$line" >&3
  done < "$shard"
done
exec 3>&-

# Validate structure (165 rows expected, same keys as Week 4)
python -m eval.adjudicate_worklist validate \
  --verdicts "$all_verdicts" \
  --expected-count 165

# Ingest into scores.db
python -m eval.store ingest-adjudications \
  --verdicts "$all_verdicts" \
  --version "$tag"

# Run gates
python -m eval.store gates \
  --version "$tag" \
  --manifest data/iterations/week4-full-pinned-manifest.jsonl

# Close experiment and spend cap
python -m eval.benchmark close-experiment \
  --name "$tag" \
  --db data/scores.db

python -m eval.benchmark close-spend-cap \
  --name week5-prompt-evidence-with-context \
  --db data/scores.db
```

### Gate bars (same as Week 4)

| gate | bar |
|------|-----|
| matched-pair audit completeness | 112/112 |
| weak-A posting floor | ≥ 25 |
| weak-set comments floor | ≥ 60 |
| weak-set recall | ≥ 0.020 |
| noise rate | ≤ 0.163 |
| true precision (all) | ≥ 0.850 |
| strong-set precision | ≥ 0.809 |

**Additional smoke gate (context retrieval):**
- `repo_context_requested` == 200
- `repo_context_retrieved` == 200

### Exit criteria

- **All gates PASS:** proceed to final-corpus evaluation (new plan section).
- **Any gate FAIL:** analyze verdicts, design Week 6 intervention, do not weaken bars.
- **Context smoke gate FAIL:** block execution; fix `fetch_pr(include_context=True)` path before continuing.

---

## Week 5 execution checklist

- [ ] Copy Week 4 manifest SHA256 into the Week 5 block.
- [ ] Verify `REVIEW_REPO_CONTEXT=true` triggers context retrieval in `engine/fetch.py`.
- [ ] Run model-run phase (resumable, 200 PRs).
- [ ] Verify context smoke gate (200/200 requested and retrieved).
- [ ] Generate worklist, shard, dispatch 15 judges (append-only protocol).
- [ ] Union verdicts, validate structure, ingest into `scores.db`.
- [ ] Run gates, close experiment, close spend cap.
- [ ] Report outcomes vs Week 4 v3 (delta in noise modes, true precision, recall).
