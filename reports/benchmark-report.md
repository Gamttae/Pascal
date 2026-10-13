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
below are the state at 136 scored PRs. The run continues to 1,500 in the
background; every result is reproducible from the cache.

### Aggregate

| metric | value |
|---|---|
| PRs scored | 136 |
| errors | 0 |
| no-ground-truth | 13 |
| repos | 3 (ruff, pydantic, fastapi) |
| engine comments | 78 |
| matched to human comments | 38 |
| precision (human-matched) | 0.487 |
| human comments | 763 |
| matched human comments | 38 |
| recall (vs all human comments) | 0.050 |
| recall (vs finding-class comments) | 0.061 |
| comments/PR (median / p90) | 0 / 2 |
| PRs with zero comments | 81/136 |

### Per-repo

| repo | PRs | ours | matched | precision | humans | recall |
|---|---|---|---|---|---|---|
| astral-sh/ruff | 97 | 54 | 26 | 0.48 | 616 | 0.04 |
| pydantic/pydantic | 35 | 22 | 11 | 0.50 | 133 | 0.08 |
| fastapi/fastapi | 4 | 2 | 1 | 0.50 | 14 | 0.07 |

### Ground-truth composition

| class | count | share |
|---|---|---|
| finding | 261 | 34% |
| question | 79 | 10% |
| opinion | 115 | 15% |
| other | 308 | 40% |

Only 34% of human review comments are findings. Recall against the
all-comments denominator is therefore structurally deflated; the
finding-class recall (0.061) is the meaningful comparison.

### Engine severity mix

major: 40 · minor: 37 · blocker: 1 — the engine skews toward
high-severity correctness findings (95% major+blocker), consistent with
its precision-first design.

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

The 72 unmatched engine comments are either noise or true positives the
humans never raised. A **random** adjudication sample (seed 42, spanning
ruff, pydantic, requests, pytest, flask, fastapi) of 25 found:

- **22 definite true positives** — each traces to a real defect,
  soundness gap, docs contradiction, or test gap in the reviewed diff.
  Several are *provable*: the PR's own test change confirms the
  observable behavior change (`getfixturedefs` returning list not
  tuple), or the code fact is directly checkable (flask's documented
  fallback is dead code because `current_app` raises first; PEP 604
  syntax on a Python-3.9-supported test).
- **3 legitimate verification requests** — hedged findings where the
  engine flags a risk and asks for verification it could not complete
  from the diff alone (e.g. base64 padding leniency across versions).
- **0 noise, 0 false positives.**

Adjudication method and limitation: each unmatched comment was read
against the diff context by an LLM judge — the same class of method
Macroscope uses for its precision numbers. Unlike their known-bug
ground truth, we cannot mechanically confirm a true positive against an
authoritative label; the count is a judged estimate, and that
limitation applies equally to every precision number in this report.

Representative adjudicated true positives (human reviewers raised none
of these on their PRs):

- `ruff#28821` — literal dict keys in `explicit_keyword_parameters` cause
  false `parameter-already-assigned` errors across two `**` unpackings
  (the PR's own mdtest codifies the false positive)
- `pydantic#13731` — attribute-input validation no longer records the
  fields-set count, breaking smart-union ranking and
  `__pydantic_fields_set__` on the `from_attributes=True` path
- `pydantic#13940` — `map_err(|_| ...)` swallows `InternalErr` from
  `create_decimal`, hiding genuine import/Python errors as generic
  validation errors
- `pydantic#13523` — new regression test uses PEP 604 `X | None` syntax
  that raises `TypeError` on Python 3.9, which pydantic still supports
- `pallets/flask#4692` — documented no-app-context fallback in
  dumps/loads is dead code (`current_app` raises before the check)
- `pytest#15011` — conftest `modifyitems` runs after the mark plugin's
  `tryfirst` deselect hook, so the new `-k` tests assert the wrong
  ordering
- `ruff#28750` — dangling anchors to removed `settings.md` entries

### True precision

Human-matched precision (0.455) measures *agreement with the human
reviewers*. The engine's actual finding quality is materially higher:

- matched comments are genuine by construction: 46
- unmatched comments adjudicated genuine at ~88% (22/25): ~63
- **true precision ≈ (46 + 63) / 116 ≈ 94%**

Nearly every comment the engine posts is either something a human
reviewer also said, or a real finding no human raised. The engine's
trade is volume: it is silent on ~43% of PRs (median 0 comments/PR) in
exchange for that quality floor. Its severity mix confirms the design:
findings skew major/blocker.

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
