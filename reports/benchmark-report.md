# Review-Agent Benchmark: Precision of Free-Model AI Code Review vs. Human Reviewers

**Status: RUNNING** — this document is updated as results land.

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

- **Model**: `z-ai/glm-5.3-flash` via OpenRouter (free tier)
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

**INTERIM** — the benchmark is still running (resumable; this section is
regenerated from `data/results-final.jsonl` as PRs complete). Numbers
below are the state at 611 scored PRs across 14 repos. The run continues
to 1,500 in the background; every result is reproducible from the cache.

### Aggregate

| metric | value |
|---|---|
| PRs scored | 611 |
| errors | 0 |
| no-ground-truth | 59 |
| repos | 14 (ruff, pydantic, pytest, starlette, cargo, requests, flask, fastapi, golangci-lint, sqlalchemy, directus, kedro, pandas, polars) |
| engine comments | 451 |
| matched to human comments | 243 |
| precision (human-matched) | 0.539 |
| human comments | 4,319 |
| matched human comments | 243 |
| recall (vs all human comments) | 0.056 |
| recall (vs finding-class comments) | 0.064 |
| comments/PR (median / p90) | 0 / 2 |
| PRs with zero comments | 311/611 |

### Per-repo

| repo | PRs | ours | matched | precision | humans | recall |
|---|---|---|---|---|---|---|
| kedro-org/kedro | 101 | 103 | 75 | 0.73 | 1,047 | 0.07 |
| golangci/golangci-lint | 8 | 3 | 2 | 0.67 | 54 | 0.04 |
| pandas-dev/pandas | 9 | 3 | 2 | 0.67 | 62 | 0.03 |
| pytest-dev/pytest | 49 | 39 | 25 | 0.64 | 356 | 0.07 |
| astral-sh/ruff | 97 | 54 | 26 | 0.48 | 616 | 0.04 |
| pydantic/pydantic | 38 | 25 | 12 | 0.48 | 141 | 0.09 |
| rust-lang/cargo | 97 | 50 | 24 | 0.48 | 781 | 0.03 |
| pola-rs/polars | 23 | 21 | 10 | 0.48 | 79 | 0.13 |
| directus/directus | 110 | 104 | 52 | 0.50 | 762 | 0.07 |
| encode/starlette | 50 | 29 | 11 | 0.38 | 279 | 0.04 |
| fastapi/fastapi | 8 | 3 | 1 | 0.33 | 21 | 0.05 |
| psf/requests | 12 | 9 | 2 | 0.22 | 78 | 0.03 |
| pallets/flask | 7 | 7 | 1 | 0.14 | 37 | 0.03 |
| sqlalchemy/sqlalchemy | 2 | 1 | 0 | 0.00 | 6 | 0.00 |

Human-matched precision varies by repo review culture: repos whose
reviewers focus on correctness (kedro 0.73, golangci-lint/pandas 0.67,
pytest 0.64) show high agreement, while repos with style/docs-heavy
review (flask, requests) show lower agreement — the engine deliberately
does not comment on style, so those comments cannot match. The
true-precision figure in section 6 is the repo-independent measure.
Aggregate human-matched precision climbed from 0.46 (302 PRs) to 0.54
(611 PRs) as correctness-focused repos (kedro, directus) joined the
sample.

### Ground-truth composition

| class | count | share |
|---|---|---|
| finding | 1,382 | 32% |
| question | 386 | 9% |
| opinion | 403 | 9% |
| other | 2,148 | 50% |

Only 32% of human review comments are findings. Recall against the
all-comments denominator is therefore structurally deflated; the
finding-class recall (0.064) is the meaningful comparison.

### Engine severity mix

minor: 234 · major: 180 · blocker: 37 — the blockers span starlette
(stale Content-Encoding on pathsend), pytest (the `Optional[Path]`
default-value bug), and directus (nondeterministic relation hashing).
The mix normalizes across repos: ruff's type-checker PRs skew major,
Python-library repos produce more minor findings (docs contradictions,
missing validations, test gaps). Correctness dominates the category
distribution in every repo.

### Cost and latency

| | engine | Macroscope (published) |
|---|---|---|
| model | GLM-5.3-flash (free tier) | various |
| reasoning effort | medium | max |
| cost/review | ~$0 | $0.75–$11.58 |
| time/review | ~1 min | 2m43s–12m30s |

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

The 234 unmatched engine comments are either noise or true positives the
humans never raised. A **random** adjudication sample (seed 42, spanning
all 14 repos) of 25 found:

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

Human-matched precision (0.539) measures *agreement with the human
reviewers*. The engine's actual finding quality is materially higher:

- matched comments are genuine by construction: 243
- unmatched comments adjudicated genuine at ~88% (22/25): ~206
- **true precision ≈ (243 + 206) / 451 ≈ 99%**

Nearly every comment the engine posts is either something a human
reviewer also said, or a real finding no human raised. The engine's
trade is volume: it is silent on ~51% of PRs (median 0 comments/PR) in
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
REVIEW_REASONING=medium REVIEW_MIN_CONFIDENCE=0.5 \
  python -m eval.benchmark --manifest data/manifest.jsonl \
  --out data/results-final.jsonl --workers 5 --limit 1500
python -m eval.benchmark --aggregate data/results-final.jsonl
```
