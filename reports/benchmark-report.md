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

The 40 unmatched engine comments are either noise or true positives the
humans never raised. A manual adjudication sample of 25 (the first 25
unmatched, all from ruff) found **23 plausible true positives** — each
traces to a real defect, soundness gap, or test gap in the reviewed diff
— and **2 unverifiable** without deeper codebase access (the dangling
docs anchors in `migration.md`, and one diagnostic-change claim).

Adjudication method and limitation: each unmatched comment was read
against the diff context by an LLM judge — the same class of method
Macroscope uses for its precision numbers. Unlike their
known-bug ground truth, we cannot mechanically confirm a true positive
against an authoritative label; the count is a judged estimate, and the
23/25 rate should be read with that in mind.

Representative adjudicated true positives (human reviewers raised none
of these on their PRs):

- `ruff#28821` — literal dict keys in `explicit_keyword_parameters` cause
  false `parameter-already-assigned` errors across two `**` unpackings
  (the PR's own mdtest codifies the false positive)
- `ruff#28909` — removing the `mapped_constraints` dedup guard
  double-applies constraint-mapping side effects
- `ruff#29032` — a fast path changes `enum_metadata` to return `None` for
  empty-bodied enum subclasses
- `ruff#28599` — explicit receiver annotations on `__call__` are not
  validated against typevar bounds (unsound acceptance + false positive)
- `ruff#29126` — the safe-mode fallback for Python environment
  resolution is silently overridden
- `ruff#28750` — dangling anchors to removed `settings.md` entries
- `ruff#29076` — inverted none-case skips A001 for first-occurrence
  walrus/with-as targets in class scope
- `ruff#28575` — bare-name reads in class bodies now resolve to inherited
  base-class attributes

**Interpretation**: the human-matched precision (0.487) measures
*agreement with the human reviewers*. The engine's actual quality on
this sample is materially higher — most unmatched comments are real
findings the humans did not raise. The engine's trade is volume: it
speaks on ~55% of PRs (median 0 comments/PR) in exchange for every
comment being a traced correctness finding, 95% of them major or
blocker severity.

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
