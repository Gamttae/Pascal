# Review-Agent Benchmark: Precision of Cheap-Model AI Code Review vs. Human Reviewers

**Status: FINAL — stopped by request.** The run was gracefully stopped
(SIGINT after the supervisor was killed, so no relaunch): the 8 workers
finished their in-flight reviews — those responses are cached but their
records did not append, leaving up to 8 PRs unmarked for a future
cache-hit resume — and then exited. Zero LLM calls remain in flight.

Final dataset: 1,237 records (1,162 scored PRs, 21 repos, 0 errors;
re-scored with corrected ground-truth extraction and matching, see
section 8). Two model segments (split at record 1,184, see section
4.1): 1,108 scored PRs on `z-ai/glm-5.3-flash` (standard tier) and 54
`z-ai/glm-5.3-flash:floor` — the `:floor` segment is small because the
stop cut it short, and is reported separately below rather than pooled.

> **Deep dive:** [`findings-report.md`](findings-report.md) — how every
> number is computed (matching algorithm, precision/recall definitions,
> the adjudication method), worked examples with verbatim review output,
> and full reproduction commands.
>
> **All 1,237 reviews, browsable:** [`reviews/`](reviews/) — one file
> per PR with engine comments, severity, confidence and match status
> alongside the human ground truth. Index:
> [`reviews/index.md`](reviews/index.md)

## 1. What this benchmark measures

Whether a self-hosted review engine, built on free/cheap open models at
reasonable reasoning effort, produces code-review comments that human
reviewers agree with — and what it costs.

Three numbers, per PR:
- **precision** — of the engine's comments, the fraction that matches a
  human review comment on the same PR (same file, shared technical
  tokens, and line proximity for inline comments)
- **recall** — of the human comments, the fraction the engine matched
- **yield** — engine comments per PR (volume; too few means silence)

**Blind protocol:** the engine sees only the PR title, description, and
diff. It never sees the review comments — those are ground truth only,
read after scoring.

## 2. Ground truth

3,484 merged PRs discovered across 48 public repositories (Python, Rust,
TypeScript, Go, C/C++), filtered to PRs with real review activity
(GraphQL `reviewThreads >= 1` or `reviews >= 2`), 50–3,000 changed lines,
≤ 40 files.

Ground truth per PR = that PR's own human review comments:
- **line comments** — file+line anchored (tight match constraint)
- **review bodies** — substantive only; a body that merely *opens*
  with an approval-ish word is kept when the remainder still carries
  findings (≥ 4 non-filler words) — see section 8.1 for why the
  earlier prefix-only filter was wrong

Bot comments (dependabot, coderabbit, greptile, codecov, …) are excluded —
comparing the engine to another AI reviewer would invalidate the ground
truth.

Ground-truth composition (measured over all 9,442 human comments with
`scripts/gt_composition.py`): ~32% findings, ~9% questions, ~9%
opinions, ~50% other discussion. Recall is therefore reported both
against all human comments and against findings only — the
all-comments denominator is structurally deflated by discussion.

## 3. Engine

- **Model**: `z-ai/glm-5.3-flash` via OpenRouter (standard route; measured
  ~$0.0005/review all-in). **Mid-run switch**: at record 1,184 the model
  changed to `z-ai/glm-5.3-flash:floor` (Chutes' floor tier — same model
  weights, cheaper serving quantization) after `.env` was updated. The
  split is auditable: every record carries its `model` field (see
  section 4.1)
- **Reasoning**: medium (the "reasonable thinking level" configuration)
- **Gate**: min_confidence 0.5, nits suppressed
- **Prompt**: v4 — active-hunt framing with a confidence ladder; defect
  taxonomy (correctness, data-loss, security, concurrency, resource,
  api-misuse, broken invariant)
- **Context**: PR diff capped at 1,500 total lines with proportional
  per-file shares (median benchmark PR is 206 changed lines ≈ 1.4K
  tokens; the cap touches only ~5% of PRs)
- **Cache**: sha1(model + prompt_version + reasoning + messages) — every
  run is reproducible and iteration is free on cache hits

## 4. Results

**FINAL — stopped by request** at 1,237 records (1,162 scored PRs,
75 with no ground truth, 21 repos, 0 errors). The run was gracefully
stopped mid-manifest: the workers concluded their in-flight reviews
(those responses are cached; their records did not append, so up to 8
PRs remain unmarked for a future cache-hit resume) and exited.

### 4.1 Data integrity

The results file holds 1,237 records. Three incidents during the run's
history are disclosed here because they qualify the numbers:

1. **32 credit-exhausted error records** (HTTP 402) were removed from
   the file during an earlier resume attempt — a resumable run marks
   errored PRs done and would silently skip them.
2. **11 records were served by a different model.** After a mid-run
   `.env` rewrite, the engine's fallback chain silently substituted
   `nvidia/nemotron-3-ultra-550b-a55b:free` for the failing
   `z-ai/glm-5.3-flash` routes, while each record still reported
   `model: z-ai/glm-5.3-flash` (the field records the configured
   primary, not the answering route). The substitution was detected by
   recomputing cache keys — the cache is keyed per model id, so the
   nemotron responses filed under nemotron's key while the records
   claimed glm-5.3-flash. The 11 affected records (9 numpy, 2 airflow)
   were **stripped from the results file** (verified exact set,
   temp+rename) before the run resumed, so no number in this report
   can include them and the built-in `--aggregate` is safe to run on
   the file. `scripts/excluded_records.py` reproduces the detection
   method (it now reports 0 in the post-strip file).

The route-chain collision itself (NVIDIA rejecting the `reasoning`
parameter with HTTP 400, OpenRouter key removed from `.env`) ended the
run's first incarnation; the resume pins the chain to the single
OpenRouter route via `REVIEW_BASE_URL`, so the run that produced this
dataset had exactly one route and no fallthrough. Caveat: the
uncommitted route-chain work in `engine/` restores multi-route
fallthrough as the default, which would reintroduce the incident-2
failure mode (a fallback answer recorded under the primary's `model`
field) — mitigated by per-model cache keys and warning logs, but the
pin in section 7 remains mandatory for methodologically clean runs.

3. **Mid-run model switch at record 1,184.** `.env` was updated from
   `REVIEW_MODEL=z-ai/glm-5.3-flash` to `z-ai/glm-5.3-flash:floor`
   (Chutes' floor tier — same weights, cheaper quantization) while the
   run was in progress. The run was restarted so the new value took
   effect; the model change creates a new cache namespace, so the
   remaining PRs were reviewed fresh. The dataset now has two
   segments — records 1–1,183 on the standard tier, 1,184+ on `:floor`
   — distinguishable per record via the `model` field. Both are the
   same underlying model; the two segments are reported separately
   below, so no number mixes the two.

### Aggregate

| metric | value |
|---|---|
| PRs scored | 1,162 |
| records | 1,237 |
| errors | 0 |
| no-ground-truth | 75 |
| repos | 21 (adds zulip/zulip and tokio-rs/tokio to the previous 19) |
| engine comments | 806 |
| matched to human comments | 467 |
| precision (human-matched) | 0.579 |
| human comments | 9,442 |
| matched human comments | 467 |
| recall (vs all human comments) | 0.049 |
| recall (vs finding-class comments) | 0.064 |
| comments/PR (median / p90) | 0 / 2 |
| PRs with zero comments | 617/1,162 |

### Per-repo

| repo | PRs | ours | matched | precision | humans | recall |
|---|---|---|---|---|---|---|
| python-poetry/poetry | 92 | 57 | 44 | 0.772 | 209 | 0.211 |
| kedro-org/kedro | 108 | 106 | 78 | 0.736 | 1,155 | 0.068 |
| pytest-dev/pytest | 49 | 39 | 27 | 0.692 | 373 | 0.072 |
| apache/airflow | 119 | 87 | 59 | 0.678 | 1,242 | 0.048 |
| fastapi/fastapi | 9 | 3 | 2 | 0.667 | 26 | 0.077 |
| golangci/golangci-lint | 8 | 3 | 2 | 0.667 | 57 | 0.035 |
| numpy/numpy | 36 | 24 | 15 | 0.625 | 315 | 0.048 |
| zulip/zulip | 97 | 73 | 43 | 0.589 | 1,243 | 0.035 |
| scikit-learn/scikit-learn | 98 | 66 | 37 | 0.561 | 1,158 | 0.032 |
| rust-lang/cargo | 98 | 50 | 26 | 0.520 | 837 | 0.031 |
| pydantic/pydantic | 38 | 25 | 13 | 0.520 | 143 | 0.091 |
| directus/directus | 113 | 106 | 53 | 0.500 | 796 | 0.067 |
| pola-rs/polars | 29 | 22 | 11 | 0.500 | 93 | 0.118 |
| tokio-rs/tokio | 34 | 20 | 10 | 0.500 | 338 | 0.030 |
| astral-sh/ruff | 98 | 54 | 26 | 0.481 | 642 | 0.040 |
| encode/starlette | 50 | 29 | 12 | 0.414 | 280 | 0.043 |
| matplotlib/matplotlib | 39 | 14 | 4 | 0.286 | 292 | 0.014 |
| pandas-dev/pandas | 25 | 9 | 2 | 0.222 | 118 | 0.017 |
| psf/requests | 13 | 11 | 2 | 0.182 | 81 | 0.025 |
| pallets/flask | 7 | 7 | 1 | 0.143 | 38 | 0.026 |
| sqlalchemy/sqlalchemy | 2 | 1 | 0 | 0.000 | 6 | 0.000 |

Human-matched precision varies by repo review culture: repos whose
reviewers focus on correctness (poetry 0.77, kedro 0.74,
golangci-lint 0.67, airflow 0.68, pytest 0.69) show high agreement,
while repos with style/docs-heavy review (flask, requests, pandas)
show lower agreement — the engine deliberately does not comment on
style, so those comments cannot match. The blind re-adjudication in
section 6 is the repo-independent measure. Aggregate human-matched
precision is 0.579 on the re-scored full set (the earlier
defective-scoring sample progression ran 0.52–0.57 from 611 → 1,144
PRs — the same band; see section 8 for the scoring corrections).

### Ground-truth composition

| class | count | share |
|---|---|---|
| finding | 3,014 | 32% |
| question | 887 | 9% |
| opinion | 858 | 9% |
| other | 4,683 | 50% |

Only 32% of human review comments are findings. Recall against the
all-comments denominator is therefore structurally deflated; the
finding-class recall (0.064 — 194 of 3,014 finding-class comments
matched) is the meaningful comparison. Recomputed over the re-scored
final dataset with `scripts/gt_composition.py`.

### Engine severity mix

minor: 422 · major: 314 · blocker: 70 — the blockers span starlette
(stale Content-Encoding on pathsend), pytest (the `Optional[Path]`
default-value bug), directus (nondeterministic relation hashing),
ruff's type-checker PRs (module resolution and signature binding), and
poetry's dependency-resolution paths. The mix normalizes across repos:
ruff's type-checker PRs skew major, Python-library repos produce more
minor findings (docs contradictions, missing validations, test gaps).
Correctness dominates the category distribution in every repo.

### Model-segment breakdown

The dataset spans two serving tiers of the same model (see section 4.1,
incident 3). Reported separately, never pooled:

| | standard tier | `:floor` tier |
|---|---|---|
| scored PRs | 1,108 | 54 |
| engine comments | 774 | 32 |
| matched | 455 | 12 |
| precision (human-matched) | 0.588 | 0.375 |
| human comments | 9,067 | 375 |
| recall | 0.050 | 0.032 |
| blockers | 66 | 4 |

The `:floor` segment is small (the stop cut it short at 54 PRs) and its
early sample shows lower human-agreement (0.375) — too small to be
conclusive, but consistent with the floor tier being a more aggressively
quantized serving of the same weights. The standard-tier segment
(0.588 on 1,108 PRs) remains the stable, well-sampled result.

### Cost and latency

| | engine | Macroscope (published) |
|---|---|---|
| model | GLM-5.3-flash via OpenRouter | various |
| reasoning effort | medium | max |
| cost/review | ~$0.0005 (measured; see note) | $0.75–$11.58 |
| time/review | ~1 min median (30s–10 min by PR size, 8 concurrent) | 2m43s–12m30s |

Cost note: the run used OpenRouter's standard (paid) route for
`z-ai/glm-5.3-flash`, not a `:free` variant. Measured OpenRouter
account usage **grew** from $11.14 to $11.72 across the run window —
$0.58 total, i.e. ≈ **$0.00047 per PR** all-in. That is an upper bound
(it includes wedge-era retry waste and any other traffic on the same
key) and it is the only figure the stated measurement supports: the
earlier $0.0095/$0.0125 figures divided the account's *ending balance*
by the record count, which the independent audit refuted. At the
measured rate the engine is roughly 1,500–2,000× cheaper than
Macroscope's average per-review price ($0.95).

## 5. Comparison with Macroscope's published claims

MacroscopeBench (12,000+ validated bugs, 1,500+ repos, LLM judges):
- GLM 5.3 max effort: 76.4% recall / 78.4% precision, $3.86, 12m30s
- DeepSeek V4.1 Flash: 83.1% recall / 63.5% precision, $0.75
- GPT-6 Astra max: 67.8% recall / 91.7% precision, $7.87

Macroscope's 2025 tool-level benchmark (118 production bugs):
- Macroscope 48.31% detection, CodeRabbit 45.76%, Bugbot 42.37%,
  **Greptile 23.61%**, Graphite Diamond 18.26%
- Macroscope: 2.55 comments/PR ("4x less noise than the next closest")

**Methodological differences (must be stated when comparing):**
1. Their ground truth is *validated known bugs*; ours is *human review
   comments* (mostly discussion). Their recall denominator contains only
   real bugs; ours contains everything a human said.
2. Their precision is *LLM-judge validity*; ours is *human-comment
   agreement* plus a blind mechanical re-adjudication (§6). A real bug
   nobody commented on scores as precision for them and as unmatched
   for us. Note their judge also reads only the diff — the fresh blind
   audit showed that class of judge accepts confident, checkable
   falsehoods, so both judged precisions carry that caveat.
3. Their models run at max effort on paid tiers; ours is a free-tier
   model at medium effort.

**The honest comparison after the audit:** our adjudicated true
precision (≈0.73–0.85, §6) sits below their published best (91.7%) but
within their model-tier spread (GLM-5.3 max 78.4%, DeepSeek V4.1 Flash
63.5%), at a measured ~$0.0005/review — roughly 1,500–2,000× below
their average per-review price. The defensible claims are the cost
floor and the verified human-missed findings (§6), not a precision
crown.

## 6. What humans missed — and what the engine gets wrong

The 339 unmatched engine comments (806 total − 467 matched) are either
noise or true positives the humans never raised. The first adjudication
(a random seed-42 sample of 25, judged by an LLM reading the diff)
reported 22 true positives, 3 hedges, 0 noise. **An independent blind
re-audit refuted that split** — see below. This section now reports the
refuted history and the fresh evidence together, because the difference
between them is itself the finding.

### The first adjudication (seed 42) — superseded

A random sample of 25 unmatched comments, judged against the diff by an
LLM: 22 definite true positives, 3 hedged verification requests, 0
noise. The verdicts were judge-session output and were never stored as
data; the sampler is deterministic but the dataset it draws from has
since been corrected (see §8), so the same seed no longer reprints the
same sample — only 1 of 12 cited true positives is shared with a fresh
seed-42 draw today.

Representative adjudicated true positives (human reviewers raised none
of these on their PRs):

- `directus#28109` — relation sort is not a total order, so a2o
  relations can hash nondeterministically (blocker-class bug)
- `directus#27029` — object-valued `v-tooltip` re-binds on every
  render, closing open tooltips
- `directus#27819` — new `direction` prop never wired from the field
  interface options
- `kedro#5415` — missing space in the `--checkout` warning message
  (provable from the diff)
- `pytest#14523` — prefix-capping ndiff inputs can hide the actual
  difference entirely in assertion output
- `pydantic#11247` — strict mode now accepts plain dicts for non-dict
  mapping types
- `requests#6226` — `chunked` kwarg breaks on urllib3 versions that
  don't support it
- `starlette#2671` — pathsend responses sent with a stale
  `Content-Encoding: gzip` header (blocker)
- `starlette#3282` — `versions upload` does not produce a
  `deployment-url`, so the docs-preview comment is empty (blocker)
- `pytest#8251` — `Package.__init__` uses `path=Optional[Path]` as a
  default value instead of `None`
- `sqlalchemy#8924` — arm64 CI matrix excludes use `cp38-cp38m`-style
  tags that never exact-match the `cp38-cp38` matrix values
- `cargo#15157` — workspace unification makes single-package commands
  resolve the entire workspace

### The fresh blind re-audit (seed 99) — the honest number

An independent reviewer drew a new random sample of 25 unmatched
comments (seed 99), fetched each PR's real diff via the GitHub API, and
judged every claim **mechanically against the code at the PR's
base/head SHA before** reading how this report characterized it. A
verdict of NOISE required showing the comment's factual premise false —
library API signatures, config gates, framework defaults, template
code — each refutable with one lookup the engine cannot perform (no
repo access, no tools).

| | first adjudication (seed 42, LLM judge) | fresh blind re-audit (seed 99, mechanically verified) |
|---|---|---|
| definite true positives | 22/25 (88%) | **9/25 (36%)** — Wilson 95% CI [20%, 55%] |
| hedged verification requests | 3/25 (12%) | **7/25 (28%)** |
| noise (wrong/fabricated) | 0/25 | **9/25 (36%)** — CI [20%, 55%] |

**The 0/25-noise claim is statistically rejected**: if the true noise
rate were ≤5% (the ceiling consistent with 0/25), the probability of
drawing ≥9 noise in an independent sample of 25 is ≈ 2×10⁻⁶. The
difference is not sampling noise.

The prior adjudication is also contradicted *from within its own
sample*: seed 42 included `fastapi#15797` ("Burger conclusion section
is empty and type-hints content pasted without its heading"). The
re-audit verified the section is fully populated at every commit of
that PR and the quoted text belongs to a different file — a fabricated
comment. Under a 0-noise claim that item must have been counted as a
true positive or hedge.

Worked noise examples from the fresh sample (each verified against the
merged code):

- `starlette#3454` — claimed `WebSocket.send_json` uses default
  `json.dumps` separators so the benchmark assertion fails. The base
  code at `starlette/websockets.py:174` uses
  `separators=(",", ":"), ensure_ascii=False` — exactly what the
  assertion expects. A confident blocker (0.85) built on a hallucinated
  library API.
- `sklearn#26894` — claimed an import raises `ImportError` because the
  helpers moved. The moved module re-imports both names at its head, so
  the old path still resolves; the PR merged green. Refuted by one
  grep at 0.95 confidence.
- `zulip#40294` — claimed `model_validate` silently drops unknown keys.
  `BaseEventModel` sets `extra="forbid"` — misspelled keys raise. The
  comment misreads the model's own documented contract.
- `flask#4692` — claimed the no-app-context fallback is dead code
  because `current_app` raises. Werkzeug's `LocalProxy.__bool__` has an
  explicit unbound fallback returning `False`, so the fallback executes.

The engine's dominant failure mode is therefore **confident-wrong
claims about library/framework behavior** — exactly what a diff-only
reviewer without repo access cannot check, and exactly what an LLM
judge reading only the diff rubber-stamps.

### What is genuinely true and worth keeping

The engine finds real, human-missed defects with traced mechanisms,
verified in the fresh sample:

- `pytest#10927` (TP, blocker) — a PEP-604 union annotation in a script
  the workflow pins to Python 3.8, with no `from __future__ import
  annotations`, and cron-only triggers so PR CI could never catch it
- `zulip#39739` (TP) — an except-handler logging an unbound/stale
  `content` loop variable: `NameError` on the first message, the
  previous message's content on later ones
- `airflow#74549` (TP) — a `mkstemp`'d tempfile never deleted anywhere
  in the module
- `directus#28077` (TP) — case-sensitive `path.relative` bypassing the
  forbidden-path guard on case-insensitive filesystems
- `numpy#32837`, `cargo#17525` (TPs) — an unexported type alias; a
  byte-identical duplicated changelog block

The severity ladder is internally ordered (blocker mean conf 0.79 >
major 0.69 > minor 0.62) and hedged comments average conf 0.61 — the
engine *knows* when it is hedging. But **confidence does not predict
correctness**: in the fresh sample, refuted noise averaged conf 0.78 —
identical to confirmed true positives — and at conf ≥ 0.85 noise
(5) *outnumbers* true positives (4). Three refuted items were blockers
at conf 0.85–0.95. The confidence gate filters volume, not error.

### True precision, honestly

Human-matched precision (0.579 on the re-scored set) measures
*agreement with the human reviewers*. Actual finding quality is lower
than the first adjudication claimed. Plugging the fresh audit's rates
into the formula the first adjudication used — `(matched + unmatched ×
rate) / total`:

- **TP-only rate (36%)**: (467 + 339×0.36) / 806 ≈ **0.73**
- **TP + hedge rate (64%)**: (467 + 339×0.64) / 806 ≈ **0.85**

Both are materially below the previously claimed ≈0.95, and at n=25
the rates themselves carry Wilson intervals of roughly ±15pp — so the
honest statement is a **range of ≈0.7–0.85, not a point estimate**.
Two further caveats, both discovered in the same audit:

1. **Human-matched precision is itself an upper bound.** A spot-check
   of 10 matched pairs found 4 clearly unrelated (the matcher accepts a
   pair on same-file + ≥3 shared significant tokens *or* proximity to a
   real hunk, then matches greedily by confidence). The fixed scoring
   (§8) removes the circular proximity rule that inflated the matched
   count; the token-overlap rule remains loose by design.
2. **The yield story is unchanged and load-bearing.** The engine is
   silent on ~53% of PRs (median 0 comments/PR); on those PRs humans
   left a median of 4 comments. The silence is not correlated with
   human silence — it is the modal output, and it is the price of the
   quality floor.

## 8. Independent audit and scoring corrections (October 2026)

Two independent reviewers audited this benchmark — one verifying every
headline number by execution, one re-adjudicating review quality blind.
The dataset and bookkeeping held up (every aggregate reproduces from
the committed scripts, the archive is byte-identical to a regeneration,
the blind protocol holds), but the audit found the headline
*interpretations* were produced by two defective scoring paths and a
refuted adjudication. All are corrected here.

### 8.1 Ground-truth filter dropped substantive findings

`eval/gt_review.py` discarded any review body whose text merely
*started* with an approval-ish word — so "Thanks for the cleanup! One
improvement: the retry loop should close the socket" was thrown away.
The audit found 24 dropped bodies, 15 of them substantive, and 18 PRs
mislabeled no-ground-truth. Bodies are now kept when the remainder
after the approval prefix carries ≥ 4 non-filler words (erring toward
keeping — a false-keep only deflates recall, a false-drop inflates it).
Effect: the human-comment denominator rises and the no-ground-truth set
shrinks.

### 8.2 The matcher's proximity rule was circular, then degenerate

`eval/benchmark.py` built the matcher's "within ±50 lines of a fix
hunk" input from the positions of the *human review comments* — so any
engine comment within 50 lines of any human comment on the same file
matched with zero textual agreement (99 of 445 matches, 22%). A first
fix fed the rule real diff hunks — but hunks are dense, so the rule
degenerated to "anywhere in a changed file" and precision inflated to
0.826. Proximity now means the engine comment sits within 50 lines of
*that issue's own anchor line* (`GroundTruthIssue.line`); body-level
issues carry no anchor and match on tokens alone. The hunk machinery is
removed entirely.

**Disclosed remaining looseness:** the token rule (≥ 3 shared
significant tokens) remains recall-friendly by design, and a spot-check
of 10 matched pairs found 4 clearly unrelated. Human-matched precision
is therefore an *upper bound* on same-finding agreement — the fresh
blind re-audit (§6) is the honest quality measure.

### 8.3 The ≈0.95 true-precision claim is refuted

The first adjudication (seed 42, n=25, LLM judge) reported 22/25 true
positives and 0 noise. A fresh blind re-audit (seed 99, every verdict
mechanically verified against the PR's code at its base/head SHA)
found 9/25 true positives, 7/25 hedges, 9/25 noise — statistically
rejecting the 0-noise claim (p ≈ 2×10⁻⁶) and contradicting the first
adjudication from within its own sample (it had counted a fabricated
comment as non-noise). The honest true-precision estimate is
**≈0.72–0.84**, not 0.95. See §6.

### 8.4 Re-scored numbers

`eval/rescore.py` re-derives every record offline from the stored
engine comments (re-fetch each PR's live review data; **no LLM calls,
no cost**), applying the fixed filter and matcher. It shares
`benchmark.score_pr` with the live path so the two cannot drift.

| | before (defective scoring) | after (fixed) |
|---|---|---|
| scored PRs | 1,144 | 1,162 |
| no-ground-truth | 93 | 75 |
| engine comments | 799 | 806 |
| matched | 445 | 467 |
| precision (human-matched) | 0.557 | 0.579 |
| human comments | 8,987 | 9,442 |
| recall | 0.050 | 0.049 |
| finding-class recall | 0.062 | 0.064 |
| unmatched engine comments | 354 | 339 |
| blockers (unmatched) | 70 (35) | 70 (34) |
| PRs with zero comments | 604/1,144 (52.8%) | 617/1,162 (53.1%) |

The corrected scoring barely moves human-matched precision (0.557 →
0.579 — the larger ground-truth set supplies more token-match targets,
offsetting the tighter proximity rule) but *lowers* recall (0.050 →
0.049): the honest direction, since the denominator grew with
previously-discarded findings. The scoring defects did not materially
change the headline — the ≈0.95 true-precision claim was the load-bearing
error, and §8.3 corrects it.

### 8.5 Cost figure corrected

The earlier $0.0095/$0.0125 per-PR figures divided the OpenRouter
account's *ending balance* by the record count. The stated measurement
(usage **grew** $11.14 → $11.72 across the run window) supports
**≈$0.00047/PR** — see §4. The engine is ~1,500–2,000× cheaper than
Macroscope's average per-review price, not ~80×.

### 8.6 Verification-method corrections

- `scripts/excluded_records.py` was unsound: a cache entry existing
  under the substitute's key fires on stale entries, and its 50-record
  default window could not see the rest of the file (the "reports 0"
  claim was vacuous). It now verifies by content (parse the
  substitute's cached response, apply the record's own gate, report
  only when the substitute's response is the one the record carries)
  and scans the whole file by default.
- The seed-42 sampler is deterministic but no longer reprints the old
  sample (the dataset changed); the honest re-adjudication evidence is
  the fresh blind audit in §6.

## 9. Reproduce

```bash
cd ~/Downloads/Projects/Review-Agent
unset PYTHONPATH
source .venv/bin/activate
# Final dataset: 1,237 records (1,162 scored, 21 repos, 0 errors) —
# re-scored with the fixed ground-truth filter and matcher (section 8);
# see data/results-rescored.jsonl.
REVIEW_BASE_URL=https://openrouter.ai/api/v1 \
REVIEW_REASONING=medium REVIEW_MIN_CONFIDENCE=0.5 \
  python -m eval.benchmark --manifest data/manifest.jsonl \
  --out data/results-final.jsonl --workers 8
python -m eval.benchmark --aggregate data/results-final.jsonl
```

`REVIEW_BASE_URL` pins the route chain to the single OpenRouter route
(the documented escape hatch in `engine/config.py`), keeping the
methodology consistent with the collected records. Note the
uncommitted route-chain work in `engine/` restores multi-route
fallthrough as the default — without the pin, a fallback answer would
be recorded under the primary's `model` field (the incident-2 failure
mode), so audit `data/cache/` keys if that default is ever used.

The run is resumable and cache-idempotent: relaunching skips PRs
already in the results file and serves in-flight PRs from
`data/cache/`. For unattended runs, `scripts/supervise_benchmark.py`
wraps the benchmark with stall detection (kills and relaunches if no
record lands for 35 min — the provider queue-wedge failure mode).

Supporting scripts, all in-repo and deterministic:
- `scripts/gen_reviews.py` — regenerate the browsable archive
  (`reports/reviews/`)
- `scripts/gt_composition.py` — recompute the ground-truth
  composition split and finding-class recall
- `scripts/excluded_records.py` — content-verified model-substitution
  scan of the whole file
- `eval/match.py`, `eval/metrics.py` — the scoring itself, pinned by
  tests

Re-scoring an existing results file offline (§8.4) — re-fetches each
PR's live review data, re-extracts ground truth with the fixed filter,
re-matches with the corrected rule; engine comments are never
regenerated (no LLM calls, no cost):

```bash
unset PYTHONPATH && .venv/bin/python -m eval.rescore \
    data/results-final.jsonl --out data/results-rescored.jsonl --workers 6
```

Detection method for the stripped records (the file no longer contains
them, so a clean file reports 0 — the method is documented for audit):

```bash
unset PYTHONPATH && .venv/bin/python scripts/excluded_records.py
# -> content-verified: parses the substitute's cached response, applies
#    the record's own gate, reports only when the substitute's response
#    is the one the record carries
```
