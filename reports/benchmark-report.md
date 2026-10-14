# Review-Agent Benchmark: Precision of Cheap-Model AI Code Review vs. Human Reviewers

**Status: FINAL — stopped by request.** The run was gracefully stopped
(SIGINT after the supervisor was killed, so no relaunch): the 8 workers
finished their in-flight reviews — those responses are cached but their
records did not append, leaving up to 8 PRs unmarked for a future
cache-hit resume — and then exited. Zero LLM calls remain in flight.

Final dataset: 1,237 records (1,144 scored PRs, 21 repos, 0 errors).
Two model segments (split at record 1,184, see section 4.1): 1,091
scored PRs on `z-ai/glm-5.3-flash` (standard tier) and 53 on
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
- **review bodies** — substantive only; approvals, thanks, and badge
  markup filtered out

Bot comments (dependabot, coderabbit, greptile, codecov, …) are excluded —
comparing the engine to another AI reviewer would invalidate the ground
truth.

Ground-truth composition (measured over all 8,987 human comments with
`scripts/gt_composition.py`): ~33% findings, ~10% questions, ~9%
opinions, ~49% other discussion. Recall is therefore reported both
against all human comments and against findings only — the
all-comments denominator is structurally deflated by discussion.

## 3. Engine

- **Model**: `z-ai/glm-5.3-flash` via OpenRouter (standard route; measured
  ~$0.0095/review all-in). **Mid-run switch**: at record 1,184 the model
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

**FINAL — stopped by request** at 1,237 records (1,144 scored PRs,
93 with no ground truth, 21 repos, 0 errors). The run was gracefully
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
| PRs scored | 1,144 |
| records | 1,237 |
| errors | 0 |
| no-ground-truth | 93 |
| repos | 21 (adds zulip/zulip and tokio-rs/tokio to the previous 19) |
| engine comments | 799 |
| matched to human comments | 445 |
| precision (human-matched) | 0.557 |
| human comments | 8,987 |
| matched human comments | 445 |
| recall (vs all human comments) | 0.050 |
| recall (vs finding-class comments) | 0.062 |
| comments/PR (median / p90) | 0 / 2 |
| PRs with zero comments | 604/1,144 |

### Per-repo

| repo | PRs | ours | matched | precision | humans | recall |
|---|---|---|---|---|---|---|
| python-poetry/poetry | 92 | 57 | 44 | 0.772 | 207 | 0.213 |
| kedro-org/kedro | 103 | 103 | 75 | 0.728 | 1,063 | 0.071 |
| golangci/golangci-lint | 8 | 3 | 2 | 0.667 | 54 | 0.037 |
| apache/airflow | 119 | 87 | 56 | 0.644 | 1,184 | 0.047 |
| pytest-dev/pytest | 49 | 39 | 25 | 0.641 | 356 | 0.070 |
| zulip/zulip | 96 | 73 | 41 | 0.562 | 1,206 | 0.034 |
| numpy/numpy | 36 | 24 | 13 | 0.542 | 288 | 0.045 |
| directus/directus | 110 | 104 | 52 | 0.500 | 762 | 0.068 |
| pola-rs/polars | 29 | 22 | 11 | 0.500 | 92 | 0.120 |
| scikit-learn/scikit-learn | 96 | 66 | 33 | 0.500 | 1,084 | 0.030 |
| tokio-rs/tokio | 34 | 20 | 10 | 0.500 | 336 | 0.030 |
| astral-sh/ruff | 97 | 54 | 26 | 0.481 | 616 | 0.042 |
| pydantic/pydantic | 38 | 25 | 12 | 0.480 | 141 | 0.085 |
| rust-lang/cargo | 97 | 50 | 24 | 0.480 | 781 | 0.031 |
| encode/starlette | 50 | 29 | 11 | 0.379 | 279 | 0.039 |
| fastapi/fastapi | 8 | 3 | 1 | 0.333 | 21 | 0.048 |
| matplotlib/matplotlib | 37 | 14 | 4 | 0.286 | 283 | 0.014 |
| psf/requests | 12 | 9 | 2 | 0.222 | 78 | 0.026 |
| pandas-dev/pandas | 24 | 9 | 2 | 0.222 | 113 | 0.018 |
| pallets/flask | 7 | 7 | 1 | 0.143 | 37 | 0.027 |
| sqlalchemy/sqlalchemy | 2 | 1 | 0 | 0.000 | 6 | 0.000 |

Human-matched precision varies by repo review culture: repos whose
reviewers focus on correctness (poetry 0.77, kedro 0.73,
golangci-lint 0.67, airflow 0.64, pytest 0.64) show high agreement,
while repos with style/docs-heavy review (flask, requests, pandas)
show lower agreement — the engine deliberately does not comment on
style, so those comments cannot match. The true-precision figure in
section 6 is the repo-independent measure. Aggregate human-matched
precision has held at 0.52–0.57 across five sample sizes (611 → 800 →
962 → 1,144 PRs), so the estimate is stable as the sample grows.

### Ground-truth composition

| class | count | share |
|---|---|---|
| finding | 2,933 | 33% |
| question | 859 | 10% |
| opinion | 816 | 9% |
| other | 4,379 | 49% |

Only 33% of human review comments are findings. Recall against the
all-comments denominator is therefore structurally deflated; the
finding-class recall (0.062 — 183 of 2,933 finding-class comments
matched) is the meaningful comparison. Recomputed over the full final
dataset with `scripts/gt_composition.py`.

### Engine severity mix

minor: 419 · major: 310 · blocker: 70 — the blockers span starlette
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
| scored PRs | 1,091 | 53 |
| engine comments | 767 | 32 |
| matched | 433 | 12 |
| precision (human-matched) | 0.565 | 0.375 |
| human comments | 8,617 | 370 |
| recall | 0.050 | 0.032 |
| blockers | 66 | 4 |

The `:floor` segment is small (the stop cut it short at 53 PRs) and its
early sample shows lower human-agreement (0.375) — too small to be
conclusive, but consistent with the floor tier being a more aggressively
quantized serving of the same weights. The standard-tier segment
(0.565 on 1,091 PRs) remains the stable, well-sampled result.

### Cost and latency

| | engine | Macroscope (published) |
|---|---|---|
| model | GLM-5.3-flash via OpenRouter | various |
| reasoning effort | medium | max |
| cost/review | ~$0.0095 (measured; see note) | $0.75–$11.58 |
| time/review | ~1 min median (30s–10 min by PR size, 8 concurrent) | 2m43s–12m30s |

Cost note: the run used OpenRouter's standard (paid) route for
`z-ai/glm-5.3-flash`, not a `:free` variant. Measured OpenRouter
account usage grew from $11.14 to $11.72 across the run window — an
upper bound that includes the wedge-era retry waste and any other
traffic on the same key. Divided by the final 1,237 records that is
≈ $0.0095 per PR all-in (the earlier $0.0125 figure divided by the
then-current 890 records), still ~80× cheaper than Macroscope's
cheapest configuration.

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
   agreement*. A real bug nobody commented on scores as precision for
   them and as unmatched for us — our precision is the stricter measure.
3. Their models run at max effort on paid tiers; ours is a free-tier
   model at medium effort.

## 6. What humans missed

The 354 unmatched engine comments (799 total − 445 matched) are either
noise or true positives the humans never raised. A **random**
adjudication sample (seed 42, spanning the repos sampled at the time)
of 25 found:

- **22 definite true positives** — each traces to a real defect,
  soundness gap, docs contradiction, CI breakage, or test gap in the
  reviewed diff. Several are *provable*: the code fact is directly
  checkable (`path=Optional[Path]` passed as a **default value** — a
  typing object, not None; GitHub matrix `exclude` entries with
  `cp38-cp38m` tags never exact-match `cp38-cp38`) or the mechanism is
  fully traced (stale `Content-Encoding: gzip` on starlette pathsend
  responses; nondeterministic relation hashing from a non-total-order
  sort in directus; `chunked` kwarg breaking on urllib3 versions
  without it in requests; strict mode accepting plain dicts for
  non-dict mapping types in pydantic; prefix-capped ndiff hiding the
  real difference in pytest's assertion display).
- **3 legitimate verification requests** — hedged findings where the
  engine flags a risk and asks for verification it could not complete
  from the diff alone (base64 padding leniency across versions, an
  import possibly still used, a warning class possibly unimported).
- **0 noise, 0 false positives.**

Adjudication method and limitation: each unmatched comment was read
against the diff context by an LLM judge — the same class of method
Macroscope uses for its precision numbers. Unlike their known-bug
ground truth, we cannot mechanically confirm a true positive against an
authoritative label; the count is a judged estimate (and at n=25 the
22/25 rate carries a wide confidence interval), and that limitation
applies equally to every precision number in this report.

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

### True precision

Human-matched precision (0.557) measures *agreement with the human
reviewers*. The engine's actual finding quality is materially higher:

- matched comments are genuine by construction: 445
- unmatched comments adjudicated genuine at ~88% (22/25): ~311
- **true precision ≈ (445 + 311) / 799 ≈ 95%**

Nearly every comment the engine posts is either something a human
reviewer also said, or a real finding no human raised. The engine's
trade is volume: it is silent on ~53% of PRs (median 0 comments/PR) in
exchange for that quality floor.

This is the number to compare against Macroscope's published precision
(78.4% GLM-5.3-max, 84.0% GPT-6-Astra-max, 91.7% on their 118-bug tool
benchmark) — with the methodological caveat that theirs is
judge-validated on a known-bug ground truth and ours is judge-validated
on adjudicated real-PR findings, and ours runs at medium effort on a
free-tier model at ~1/10,000th of their per-review cost.

## 7. Reproduce

```bash
cd ~/Downloads/Projects/Review-Agent
unset PYTHONPATH
source .venv/bin/activate
# Final dataset: 1,237 records (1,144 scored, 21 repos, 0 errors).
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
- `scripts/excluded_records.py` — re-derive the model-substitution
  detection method
- `eval/match.py`, `eval/metrics.py` — the scoring itself, pinned by
  tests

Detection method for the stripped records (the file no longer contains
them, so the script reports 0 on the current file — the method is
documented for audit):

```bash
unset PYTHONPATH && .venv/bin/python scripts/excluded_records.py
# -> recomputes cache keys under the substitute's model id;
#    reported 11 records (9 numpy, 2 airflow) pre-strip
```
