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

The manifest is frozen. Do not regenerate or substitute rows. The SHA256
guard must match Week 4's manifest.

```bash
set -euo pipefail
cd /Users/alex/Downloads/Projects/Review-Agent

# Reuse Week 4's pinned manifest (same 200 PRs, same order)
W5_MANIFEST_SHA256=a34f4a773ccf10d217822d04e902870b7c98f4dd03965511457afc7b5ae384c9
MANIFEST=data/iterations/week35-pinned-manifest.jsonl
test -f "$MANIFEST" || { echo "Week 4 pinned manifest missing"; exit 1; }
test "$(shasum -a 256 "$MANIFEST" | cut -d' ' -f1)" = "$W5_MANIFEST_SHA256" || {
  echo "Manifest SHA256 mismatch — do not substitute rows"; exit 1; }

# Link manifest into Week 5 iteration dir
mkdir -p data/iterations/week5-prompt-evidence-repo-context-v1
ln -sf ../week35-pinned-manifest.jsonl \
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
.venv/bin/python -m eval.benchmark --manifest "$MANIFEST" \
  --budget-manifest "$MANIFEST" --expected-budget-manifest-sha256 "$W5_MANIFEST_SHA256" \
  --out "$complete" --workers 1 --limit 200 \
  --experiment-id "$tag" --spend-cap-id week5-prompt-evidence-with-context \
  --experiment-budget-usd 300.00 --run-tag "$tag" \
  --max-review-cost-usd 300.00 \
  --max-rpc-cost-usd 0.50 \
  --max-completion-tokens 65536 --provider-only "Sail Research"

# Verify manifest coverage and context smoke gate (200 PRs, context per-PR)
.venv/bin/python -c "
import json
complete = [json.loads(l) for l in open('$complete')]
assert len(complete) == 200, f'Expected 200 rows, got {len(complete)}'
ctx_requested = sum(1 for r in complete if r.get('repo_context_requested', 0) > 0)
ctx_retrieved = sum(1 for r in complete if r.get('repo_context_retrieved', 0) > 0)
print(f'context requested: {ctx_requested}/200')
print(f'context retrieved: {ctx_retrieved}/200')
assert ctx_requested == 200, 'repo_context_requested must be 200'
assert ctx_retrieved == 200, 'repo_context_retrieved must be 200'
print('✓ context smoke gate passed')
"

.venv/bin/python -m eval.benchmark --validate-serving "$complete" \
  --validate-manifest "$MANIFEST"
.venv/bin/python -m eval.store ingest "$complete" --version "$tag"
```

### Matched-pair audit phase (same protocol as Week 4 v3)

```bash
set -euo pipefail
unset PYTHONPATH
tag=week5-prompt-evidence-repo-context-v1
complete=data/iterations/${tag}-complete.jsonl
PAIR_DIR=data/iterations/${tag}-matched-audit
mkdir -p "$PAIR_DIR"

.venv/bin/python scripts/adjudicate_worklist.py matched-worklist \
  --all-records --results "$complete" --out-dir "$PAIR_DIR" --shard-size 12

# Stop for pair auditors to verify each candidate at pinned source.
# They receive no ground-truth text beyond the shard, no blind verdicts,
# no human review materials. After verdict shards are complete, validate:
test -f "$PAIR_DIR/match-verdicts.jsonl"
.venv/bin/python scripts/adjudicate_worklist.py validate-matched \
  --all-records --out-dir "$PAIR_DIR" --results "$complete" \
  --verdicts "$PAIR_DIR/match-verdicts.jsonl"
.venv/bin/python -m eval.store ingest-match-adjudications \
  "$PAIR_DIR/match-verdicts.jsonl" --version "$tag"
```

### Blind adjudication phase (same protocol as Week 4 v3)

```bash
set -euo pipefail
unset PYTHONPATH
tag=week5-prompt-evidence-repo-context-v1
complete=data/iterations/${tag}-complete.jsonl
BLIND_DIR=data/iterations/${tag}-blind-adjudication
mkdir -p "$BLIND_DIR"

.venv/bin/python scripts/adjudicate_worklist.py worklist \
  --all-records --results "$complete" \
  --matched-audit-verdicts "$PAIR_DIR/match-verdicts.jsonl" \
  --out-dir "$BLIND_DIR" --shard-size 12

# Stop for blind judges to verify every unmatched output against source
# at the pinned commit. They receive no ground-truth text, pair verdicts,
# or human review materials. After blind verdict shards are complete:

set -o noclobber
all_verdicts="$BLIND_DIR/all-verdicts.jsonl"
test ! -e "$all_verdicts" && test ! -L "$all_verdicts" || {
  echo "$all_verdicts exists — archive or remove first"; exit 1; }

exec 3>"$all_verdicts"
for shard in "$BLIND_DIR"/shard-*-verdicts.jsonl; do
  test -f "$shard" || continue
  while IFS= read -r line; do
    echo "$line" >&3
  done < "$shard"
done
exec 3>&-

# Validate structure (165 rows expected, same keys as Week 4)
.venv/bin/python scripts/adjudicate_worklist.py validate \
  --all-records --out-dir "$BLIND_DIR" --results "$complete" \
  --matched-audit-verdicts "$PAIR_DIR/match-verdicts.jsonl" \
  --verdicts "$all_verdicts"

# Ingest into scores.db
.venv/bin/python -m eval.store ingest-adjudications \
  "$all_verdicts" --version "$tag"
```

### Gate evaluation and close

```bash
set -euo pipefail
unset PYTHONPATH
VERSION=week5-prompt-evidence-repo-context-v1
COMPLETE=data/iterations/${VERSION}-complete.jsonl
set -e
.venv/bin/python -m eval.store gates --version "$VERSION" --sets eval/sets
GATE_STATUS=$?
set -e
.venv/bin/python -m eval.benchmark --close-experiment "$VERSION"
.venv/bin/python -m eval.benchmark --close-spend-cap week5-prompt-evidence-with-context
exit "$GATE_STATUS"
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
- **Any gate FAIL:** analyze verdicts, design Week 6 intervention, do not
  weaken bars.
- **Context smoke gate FAIL:** block execution; fix
  `fetch_pr(include_context=True)` path before continuing.

Do not run final-corpus goals on this 200-PR cohort. If a provider budget
stop happens before completion, preserve the partial raw file and unresolved
reservations; do not retry or merge that route. Close the route experiment
and campaign cap only after all adjudication is complete.