# Gaps to beat Macroscope, and the game plan

Status date: 2026-10-15. All numbers from the re-scored benchmark
(`data/results-rescored.jsonl`, version `rescored` in `data/scores.db`)
and the independent blind audit (seed 99, mechanically verified).
Iteration harness: the fixed sets in `eval/sets/` and the score store
`eval/store.py`.

## 1. Where we stand

| | this engine | Macroscope (published) |
|---|---|---|
| human-matched precision | 0.579 | not published |
| true precision (blind mechanical re-adjudication) | ≈0.73–0.85 | 91.7% (GPT-6-Astra-max, LLM-judged) |
| tool-level detection (118 production bugs) | not measured | 48.31% |
| recall vs human finding-class comments | 0.064 | n/a (different ground truth) |
| comments/PR | 0.69 mean, 0 median | 2.55 |
| cost/review | ~$0.0005 | ~$0.95 avg |

Honest read: we are **below** Macroscope's best published precision,
**within** their model-tier spread (GLM-5.3 max 78.4%, DeepSeek 63.5%),
at ~1,500–2,000× lower cost and medium effort on a cheap model. The
cost floor is not in doubt; precision is the gap. Note their precision
is also LLM-judged on a diff-only read — the same class of judge our
fresh audit showed accepts confident, checkable falsehoods — so both
numbers carry that caveat.

## 2. The gaps, prioritized

### P0-1 — Noise: 36% of unmatched comments are wrong or fabricated

The blind audit's headline: 9 of 25 fresh-sampled unmatched comments
were noise (Wilson CI 20–55%). The dominant failure mode is
**confident-wrong claims about library/framework behavior that a
diff-only reviewer cannot verify** — a `send_json` separator claim
refuted by the base source, an import-resolution claim refuted by the
moved module's re-import, a pydantic `extra`-keys claim refuted by
`extra="forbid"`. Worse, **confidence does not predict correctness**:
refuted noise averaged conf 0.78, identical to confirmed true
positives; at conf ≥ 0.85 noise outnumbers true positives. The
confidence gate filters volume, not error.

Fix directions, in order of expected yield:
1. **Prompt discipline** — every claim must rest on a quoted diff line;
   asserting external library/API behavior not visible in the diff is
   forbidden (this is the noise class, verbatim).
2. **Repo-context retrieval** (codebase-memory-mcp / KG pilot) — lets
   the engine check library-behavior claims against the actual repo.
   This is the make-or-break investment; it serves P0-1 and P1-1.
3. **Verification pass** — a cheap second model checks each finding
   against the diff before posting ("self-review before comment").
4. **Gate recalibration** — the current conf 0–1 ladder does not
   separate TP from noise; recalibrate or replace it.

Bar (final state): blind-adjudicated noise < 10%, true precision
≥ 0.90. Week 1's interim bar is ≥ 0.85 — the staged reading, stated
so the two numbers don't read as a contradiction.

### P0-2 — Measurement integrity at scale

The first adjudication was an LLM judge reading only the diff; it
counted a fabricated comment as a true positive. The token matcher
still false-matches (4 of 10 spot-checked matched pairs were
unrelated). Scoring must not again produce a number that a mechanical
check refutes.

Fix (delivered): mechanical re-adjudication is the standing method —
the weak set's ~95 unmatched comments adjudicated exhaustively (the
seed-99 n=25 sample was the spot-check protocol, superseded in §3: at
n=25 the Wilson half-width is ±17.6pp, so "noise < 10%" was not
resolvable),
and verdicts are stored as data — `eval/store.py` has an
`adjudications` table (`ingest-adjudications` loads
{repo, number, title, verdict, evidence} JSONL; `adjudications`
reports the TP/hedge/noise rates the gates below are denominated in).
The matcher's false-match rate is measurable via the same store: the
`by_severity` slice's `matched` flag is the token/line matcher's, and
its false-match rate stays on the audit record until re-measured on a
fixed sample each iteration.

### P1-1 — Yield/recall: the engine is silent on 53% of PRs

On zero-comment PRs, humans left a median of 4 comments. Finding-class
recall is 0.064 (194 of 3,014). The engine deliberately skips
docs/process/style — by design — but the silence is not correlated
with human silence; it is the modal output.

Fix: the same repo-context retrieval (catches what diff-only misses);
optionally a second "breadth" pass for docs/test-gap findings; per-PR
"reviewed, no findings" summary comments so silence is legible.

Bar: on weak-set stratum B, > 50% of PRs receive at least one
substantive comment; corpus-wide finding-class recall ≥ 0.15 as the
final-state bar. The Week-2 interim gate is restated relative to the
frozen baseline below (weak-set recall ≥ 0.02): stratum-B recall is
currently 0/777 = 0.000 (the weak-set-wide 0.006 is entirely stratum
A's), so a 0.15 gate set on that quantity is a jump the go/no-go
would never fire on.

### P1-2 — Delivery layer (service plumbing, not research)

No GitHub App, webhooks, inline comments, spend caps, or per-review
attestation. The `:floor` tier's precision drop (0.375 vs 0.588
standard) is exactly why per-review model/provider/quantization
attestation matters.

Bar: end-to-end review on a test repo with spend caps, and every
posted review recording model + provider + quantization in the store.

### P2-1 — Corpus scale

1,237 of the 3,484-PR manifest. The eval sets keep comparisons fixed
while the corpus grows for statistical power; resume is
cache-idempotent.

### P2-2 — Model tier management

Cheapest-provider pinning is implemented (`engine/providers.py`).
Next: pin quantizations alongside providers; monitor per-tier
precision in the store so a cheap tier never silently degrades
quality.

## 3. The game plan

Sequenced so each week's result gates the next. Every iteration is
scored on the fixed sets and recorded via `eval.store ingest
--version <tag>`.

**Standing protocol for every iteration (all weeks).** Score both sets
in **one** benchmark run over a combined manifest
(`cat eval/sets/weak.jsonl eval/sets/strong.jsonl`), and **ingest
once**: `eval.store ingest <run>.jsonl --version <tag>`. `ingest`
replaces *all* rows for a version (delete-then-insert, so a re-ingest
is idempotent) — which means a second ingest under the same tag would
wipe the first set's rows, so never split the run across ingests; a
re-ingest also drops that version's verdicts, so after any re-run,
adjudicate the new run's unmatched comments afresh — never re-load
the old verdicts file, which may judge comments the new run no longer
posts (or posts differently). The verdict validator checks every verdict
against the run's `engine_comments`, so the run must be in the store
before the verdicts, and rejects a verdict whose title is shared by
several unmatched comments on one PR — the gate rates join verdicts
to comments by title, so one verdict cannot be attributed to one
comment and would multiply into several data points. Then take the
*unmatched* engine comments on the weak set
(baseline: 95 — small enough to adjudicate exhaustively, so
no sampling error) and judge each mechanically against the PR's code;
the gates read only these verdicts — a stray verdict on a matched or
strong-set comment cannot move them — and report n/a until *every*
unmatched weak comment has one. Store the verdicts with
`eval.store ingest-adjudications` (same `--version`) and read the
rates with `eval.store adjudications`. Evaluate every gate with
`eval.store gates --version <tag>`. (The seed-99 n=25 sample is
superseded: at n=25 the Wilson half-width is ±17.6pp, so "noise < 10%"
was not resolvable; the weak set's 95 unmatched comments close that
gap at one script run.)

**Week 1 — noise iteration (weak set).**

```bash
unset PYTHONPATH
# Standard tier — NOT :floor (0.375 precision vs 0.588; the explicit
# REVIEW_MODEL export below pins the run whatever engine/config.py's
# DEFAULT_MODEL is currently set to).
# Substitute <tag> (e.g. v5-prompt) everywhere below.
export REVIEW_MODEL=z-ai/glm-5.3-flash
export REVIEW_REASONING=medium REVIEW_MIN_CONFIDENCE=0.5
export REVIEW_BASE_URL=https://openrouter.ai/api/v1

# 1. score BOTH sets in one run — one manifest, one results file
mkdir -p data/iterations
cat eval/sets/weak.jsonl eval/sets/strong.jsonl \
  > data/iterations/<tag>-both.jsonl
.venv/bin/python -m eval.benchmark --manifest data/iterations/<tag>-both.jsonl \
  --out data/iterations/<tag>-results.jsonl --workers 8

# 2. ingest ONCE per version — `ingest` replaces ALL rows for a
#    version (delete-then-insert, for idempotent re-ingest), so a
#    second ingest under the same tag would wipe the first set
.venv/bin/python -m eval.store ingest data/iterations/<tag>-results.jsonl \
  --version <tag>

# 3. adjudicate the weak set's ~95 unmatched comments exhaustively —
#    the gates go n/a until every one has a verdict — then store the
#    verdicts and evaluate every gate in one command
.venv/bin/python -m eval.store ingest-adjudications verdicts.jsonl \
  --version <tag>
.venv/bin/python -m eval.store gates --version <tag> --sets eval/sets
```

Prompt v5: diff-anchored claims, no external-behavior assertions; add
the verification pass if the cheap model holds precision. Gates — all
must hold, because each is individually satisfiable by the engine
going quiet:

1. weak-set blind-adjudicated noise ≤ the live bar — **implied by
   gate 2, not independent**: gate 2 requires tp_rate ≥ (0.85×posted
   − matched)/unmatched over the same verdicts, and tp + hedge + noise
   = 1 with hedge ≥ 0 forces noise ≤ 1 − that. `eval.store gates`
   derives the bar per-run — 16.1% at the frozen baseline's 102/7 mix
   — so the two gates cannot contradict. A hardcoded 16.1% does: at
   posted=60, matched=7, gate 2's bar admits noise up to 16.98%
   (tp=44 of 53 unmatched), and the hardcoded bar fails that run gate
   2 accepts. The gates are one constraint stated twice; the noise
   figure is the human-readable face of it. Measured over ALL ~95
   baseline unmatched comments, not a sample — enforced: gates 1-2
   report n/a until every unmatched weak comment has a verdict, and a
   stray verdict on a matched or strong-set comment cannot move them.
2. weak-set true precision ≥ 0.85 — `(matched + unmatched×tp_rate) /
   posted`, with tp_rate from the stored verdicts. Caveat: the
   `matched` term credits the token/line matcher, whose spot-checked
   false-match rate is ~4/10 — the bar is easier to clear than it
   should be: as written it needs tp_rate ≥ 0.839; discounting the
   matched term by the false-match rate raises the requirement to
   tp_rate ≥ 0.868 (≈3pp optimistic in the pass direction), a
   systematic optimism in a document whose posture is refusing exactly
   that. Stated, not corrected: the matched-term discount awaits the
   per-iteration false-match re-measurement;
3. **volume floor (the anti-silence guard):** the engine must still
   post on ≥ 25 of the 42 weak-A PRs that currently get comments, and
   ≥ 60 of the baseline 102 weak-set comments total. The engine's
   modal failure is silence — without this floor, "noise down" can be
   bought by posting nothing;
4. **regression guard:** strong-set human-matched precision ≥ its own
   frozen baseline **0.809** (182/225 on the rescored set — not the
   corpus-wide 0.579; a bar set at the corpus number would permit a
   23-point regression on the very set designed to catch one). Reports
   n/a when no strong-set PR was scored under the version — a
   mid-protocol check must not read as a measured 0.000 regression.

Every gate value is computed by one command — no hand arithmetic:
`python -m eval.store gates --version <tag>` (exit 0 = all pass; gates
1–2 report n/a until the verdicts are ingested and gate 5 until the
strong run is — n/a is itself the signal the standing protocol wasn't
run). The header also reports the set-scoped weak-set recall
(matched_gt/gt_issues over `eval/sets/weak.jsonl`), the Week-2
go/no-go's first criterion below — a measured context number, not a
gate row, and n/a until every weak-set PR has a scored record: a
split run scoring only stratum A is indistinguishable in every other
gate (B contributes only zeros) yet would shrink the denominator and
read 0.022 across the Week-2 bar from the same 7 matched findings.

**Week 2 — repo-context pilot (weak set).** Wire codebase-memory-mcp
retrieval; re-run Week 1's best config with the same gates.
Go/no-go — either, measured against the frozen baselines (weak-set
recall 0.006 — of which stratum B contributes 0/777 = 0.000, the
figure is entirely stratum A's; stratum-B yield is 0%):

- weak-set recall ≥ 0.02 (≈ 3× baseline; reported in the gates header,
  set-scoped over `eval/sets/weak.jsonl` — 0.006 at the frozen
  baseline), or
- blind-adjudicated noise at or under the live bar (gate 2's implied
  ceiling — 16.1% at the baseline mix) with the Week-1 volume floor
  held.

If neither moves, the product stays a price play on the safety net
rather than a precision play.

**Week 3 — delivery layer.** GitHub App, webhooks, inline comments,
spend caps, per-review attestation. Plumbing; no model changes.

**Week 4 — scale and lock in.** Resume the corpus (cache-idempotent),
full re-benchmark, mechanical re-adjudication of the delta, and a
store-driven before/after report.

## 4. The iteration harness (already built)

- `eval/sets/weak.jsonl` — 100 PRs: 42 confident-wrong (stratum A;
  the pool caps there — posting-wrong is rare on well-reviewed PRs,
  a hypothesis, not an established finding) + 58
  silent-where-humans-rich (stratum B). Standard tier only; ≥ 2 (A) /
  ≥ 6 (B) human comments; repo-capped.
- `eval/sets/strong.jsonl` — 100 regression-guard PRs (≥ 50% of
  comments matched, ≥ 4 human comments, repo-capped at 15).
- Disjoint, deterministic (seed 20261014); regenerate with
  `python -m eval.eval_sets data/results-rescored.jsonl --out eval/sets`.

**Frozen baselines (rescored scoring, the numbers every gate is
measured against):**

| set | PRs | comments | matched | precision | recall | unmatched |
|---|---|---|---|---|---|---|
| weak | 100 | 102 | 7 | 0.069 | 0.006 | 95 |
| strong | 100 | 225 | 182 | **0.809** | 0.120 | 43 |

- `eval/store.py` — SQLite at `data/scores.db`; `ingest` (versioned,
  idempotent), `report` (aggregate, by repo, by model, by severity),
  `versions`. Both scoring versions are already loaded
  (`original`, `rescored`), so the scoring corrections are queryable,
  not just documented.
- `eval/store.py ingest-adjudications` / `adjudications` — the blind
  re-adjudication verdict table (tp/hedge/noise + evidence per
  comment) and its rates; the standing iteration protocol stores
  verdicts here so every gate is computable from the DB.
