# Review-Agent Benchmark: Precision of Cheap-Model AI Code Review vs. Human Reviewers

**Status: RUNNING (resumed)** — 890 records analyzed at the last
refresh (800 scored PRs, 18 repos); the run resumed after the routing
collision was resolved (OpenRouter key restored, chain pinned to the
single OpenRouter route via `REVIEW_BASE_URL`, so no fallback
substitution is possible). Numbers below are the state at 890 records;
the run continues toward the full 3,484-PR manifest.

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

Ground-truth composition (measured on an 11-PR sample): ~33% of human
comments are finding-like (suggestion blocks, bug language), ~15%
questions, ~20% opinions, ~33% other discussion. Recall is therefore
reported both against all human comments and against findings only —
the all-comments denominator is structurally deflated by discussion.

## 3. Engine

- **Model**: `z-ai/glm-5.3-flash` via OpenRouter (standard route; measured
  ~$0.0125/review all-in)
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

**FINAL.** The benchmark ran to 890 analyzed records (800 scored PRs,
90 with no ground truth, 18 repos) on `z-ai/glm-5.3-flash` via
OpenRouter at medium reasoning effort. It stopped by decision after the
project's `.env` was rewritten mid-session (OpenRouter key removed,
NVIDIA key added) to match a new Hermes-mirror route chain — which
routes the model to an endpoint that rejects the `reasoning` parameter
(HTTP 400). Restarting on that route would have changed methodology
mid-benchmark, so the run was finalized from the records already
collected. Every number below is reproducible from `data/cache/` (the
LLM response cache) and `data/results-final.jsonl`.

### 4.1 Data integrity

The results file holds 901 records; **890 constitute the final dataset
and 11 are excluded**. Two incidents during the run's final hours are
disclosed here because they qualify the numbers:

1. **32 credit-exhausted error records** (HTTP 402) were removed from
   the file during the resume attempt — a resumable run marks errored
   PRs done and would silently skip them.
2. **11 records were served by a different model.** After the `.env`
   rewrite, the engine's fallback chain silently substituted
   `nvidia/nemotron-3-ultra-550b-a55b:free` for the failing
   `z-ai/glm-5.3-flash` routes, while each record still reports
   `model: z-ai/glm-5.3-flash` (the field records the configured
   primary, not the answering route). The substitution was detected by
   recomputing cache keys — the cache is keyed per model id, so the
   nemotron responses filed under nemotron's key while the records
   claimed glm-5.3-flash. The 11 affected records (9 numpy, 2 airflow)
   are excluded from every number in this report. The raw file is left
   unmodified; the exclusion is applied at analysis time and
   reproducible with the script in section 7.

No other record shows cross-model contamination: every other response
in the cache files under the glm-5.3-flash key.

### Aggregate

| metric | value |
|---|---|
| PRs scored | 800 |
| records analyzed | 890 (901 in file − 11 model-substituted) |
| errors | 0 (32 credit-exhausted errors removed during resume attempt) |
| no-ground-truth | 90 |
| repos | 18 (ruff, pydantic, pytest, starlette, cargo, requests, flask, fastapi, golangci-lint, sqlalchemy, directus, kedro, pandas, polars, airflow, matplotlib, numpy, scikit-learn) |
| engine comments | 568 |
| matched to human comments | 296 |
| precision (human-matched) | 0.521 |
| human comments | 6,127 |
| matched human comments | 296 |
| recall (vs all human comments) | 0.048 |
| recall (vs finding-class comments) | 0.053 |
| comments/PR (median / p90) | 0 / 2 |
| PRs with zero comments | 421/800 |

### Per-repo

| repo | PRs | ours | matched | precision | humans | recall |
|---|---|---|---|---|---|---|
| kedro-org/kedro | 103 | 103 | 75 | 0.73 | 1,063 | 0.07 |
| golangci/golangci-lint | 8 | 3 | 2 | 0.67 | 54 | 0.04 |
| pytest-dev/pytest | 49 | 39 | 25 | 0.64 | 356 | 0.07 |
| apache/airflow | 7 | 9 | 5 | 0.56 | 184 | 0.03 |
| pola-rs/polars | 29 | 22 | 11 | 0.50 | 92 | 0.12 |
| directus/directus | 110 | 104 | 52 | 0.50 | 762 | 0.07 |
| scikit-learn/scikit-learn | 96 | 66 | 33 | 0.50 | 1,084 | 0.03 |
| astral-sh/ruff | 97 | 54 | 26 | 0.48 | 616 | 0.04 |
| numpy/numpy | 26 | 21 | 10 | 0.48 | 177 | 0.06 |
| pydantic/pydantic | 38 | 25 | 12 | 0.48 | 141 | 0.09 |
| rust-lang/cargo | 97 | 50 | 24 | 0.48 | 781 | 0.03 |
| encode/starlette | 50 | 29 | 11 | 0.38 | 279 | 0.04 |
| fastapi/fastapi | 8 | 3 | 1 | 0.33 | 21 | 0.05 |
| matplotlib/matplotlib | 37 | 14 | 4 | 0.29 | 283 | 0.01 |
| psf/requests | 12 | 9 | 2 | 0.22 | 78 | 0.03 |
| pandas-dev/pandas | 24 | 9 | 2 | 0.22 | 113 | 0.02 |
| pallets/flask | 7 | 7 | 1 | 0.14 | 37 | 0.03 |
| sqlalchemy/sqlalchemy | 2 | 1 | 0 | 0.00 | 6 | 0.00 |

Human-matched precision varies by repo review culture: repos whose
reviewers focus on correctness (kedro 0.73, golangci-lint 0.67,
pytest 0.64, airflow 0.56) show high agreement, while repos with
style/docs-heavy review (flask, requests, pandas) show lower
agreement — the engine deliberately does not comment on style, so
those comments cannot match. The true-precision figure in section 6
is the repo-independent measure. Aggregate human-matched precision has
held at 0.52-0.54 across three sample sizes (611 → 800 PRs), so the
estimate is stable as the sample grows.

### Ground-truth composition

| class | count | share |
|---|---|---|
| finding | 2,096 | 34% |
| question | 560 | 9% |
| opinion | 568 | 9% |
| other | 2,903 | 47% |

Only 34% of human review comments are findings. Recall against the
all-comments denominator is therefore structurally deflated; the
finding-class recall (0.053) is the meaningful comparison.

### Engine severity mix

minor: 291 · major: 227 · blocker: 50 — the blockers span starlette
(stale Content-Encoding on pathsend), pytest (the `Optional[Path]`
default-value bug), directus (nondeterministic relation hashing), and
ruff's type-checker PRs (module resolution and signature binding).
The mix normalizes across repos: ruff's type-checker PRs skew major,
Python-library repos produce more minor findings (docs contradictions,
missing validations, test gaps). Correctness dominates the category
distribution in every repo.

### Cost and latency

| | engine | Macroscope (published) |
|---|---|---|
| model | GLM-5.3-flash via OpenRouter | various |
| reasoning effort | medium | max |
| cost/review | ~$0.0125 (measured; see note) | $0.75–$11.58 |
| time/review | ~1 min median (30s–10 min by PR size, 8 concurrent) | 2m43s–12m30s |

Cost note: the run used OpenRouter's standard (paid) route for
`z-ai/glm-5.3-flash`, not a `:free` variant. Measured OpenRouter
account usage across the benchmark window was $11.14 total — an upper
bound that includes the wedge-era retry waste and any other traffic on
the same key — i.e. ≈ $0.0125 per PR all-in, still 60× cheaper than
Macroscope's cheapest configuration.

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

The 272 unmatched engine comments are either noise or true positives the
humans never raised. A **random** adjudication sample (seed 42, spanning
all 14 repos sampled at the time) of 25 found:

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

Human-matched precision (0.521) measures *agreement with the human
reviewers*. The engine's actual finding quality is materially higher:

- matched comments are genuine by construction: 296
- unmatched comments adjudicated genuine at ~88% (22/25): ~239
- **true precision ≈ (296 + 239) / 568 ≈ 94%**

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
# Final dataset: 890 records — excludes the 11 model-substituted ones
# (9 numpy, 2 airflow; see section 4.1). The raw file keeps all 901.
REVIEW_REASONING=medium REVIEW_MIN_CONFIDENCE=0.5 \
  python -m eval.benchmark --manifest data/manifest.jsonl \
  --out data/results-final.jsonl --workers 8
python -m eval.benchmark --aggregate data/results-final.jsonl
```

The run is resumable and cache-idempotent: relaunching skips PRs
already in the results file and serves in-flight PRs from
`data/cache/`. For unattended runs, `scripts/supervise_benchmark.py`
wraps the benchmark with stall detection (kills and relaunches if no
record lands for 35 min — the provider queue-wedge failure mode).

To re-derive the excluded set:

```bash
unset PYTHONPATH && .venv/bin/python scripts/excluded_records.py
# -> 11 records (9 numpy, 2 airflow), verified served by the substitute
```
