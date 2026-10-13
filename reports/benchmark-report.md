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

*[filled when the run completes]*

### Aggregate

| metric | value |
|---|---|
| PRs scored | |
| engine comments | |
| precision (vs human comments) | |
| recall (vs all human comments) | |
| recall (vs finding-class comments) | |
| comments/PR (median) | |
| repos covered | |

### Per-repo table

*[generated from results JSONL]*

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

Unmatched engine comments are either noise or true positives the humans
never raised. A sample is adjudicated manually and reported as the
engine's *added value* over the human review.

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
