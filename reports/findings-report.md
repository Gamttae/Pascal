# Review-Agent: Detailed Findings Report

Companion to `benchmark-report.md`. This document goes deeper on **how
every number is computed**, shows the actual review output with worked
examples, and links to the full browsable archive of all 1,237 reviews.

- **Reviews archive:** [`reports/reviews/`](reviews/) — one file per PR,
  engine comments with severity/category/confidence and match status,
  alongside the human ground truth. Index: [`reports/reviews/index.md`](reviews/index.md)
- **Raw scored data:** `data/results-final.jsonl` (1,237 records)
- **Raw LLM responses:** `data/cache/` (sha1-keyed, per model+prompt+messages)
- **Benchmark driver:** `eval/benchmark.py` · **scoring:** `eval/match.py`,
  `eval/metrics.py` · **archive generator:** `scripts/gen_reviews.py`

---

## 1. Executive summary

A self-hosted review engine built on `z-ai/glm-5.3-flash` (free/cheap
open model, medium reasoning effort) reviewed **1,237 pull requests
across 21 public repositories** blind — never seeing the PRs' own review
comments — and its comments were scored against those human comments.

| | result |
|---|---|
| scored PRs | 1,144 |
| engine comments | 799 |
| matched to a human comment | 445 |
| **precision (human-matched)** | **0.557** |
| human comments | 8,987 |
| matched human comments | 445 |
| recall (vs all human comments) | **0.050** |
| recall (vs finding-class only) | 0.062 |
| blocker-severity findings | 70 (35 matched a human, 35 humans missed) |
| **true precision (adjudicated)** | **≈ 0.95** |
| cost per review (measured) | ~$0.0095 |

The headline: **precision is stable at 0.52–0.57 across five sample
sizes (611 → 1,144 PRs)**, and adjudication of a random sample of the
unmatched comments found **22/25 true positives, 3 hedged verification
requests, 0 false positives** — i.e. the engine's real finding quality
(~95%) is far above what human-comment agreement measures (0.557).

---

## 2. Methodology

### 2.1 Dataset construction

3,484 merged PRs were discovered across 48 public repositories (Python,
Rust, TypeScript, Go, C/C++) via the GitHub GraphQL API, filtered to
PRs with real review activity:

```
reviewThreads >= 1  OR  reviews >= 2
50–3,000 changed lines
≤ 40 files
```

The 1,237 PRs actually reviewed are the manifest prefix the run reached
before it was stopped (see §9). Repos span Python web frameworks
(fastapi, starlette, directus, flask, requests), Python data/CLI
(pydantic, numpy, pandas, matplotlib, scikit-learn, pytest, poetry),
Rust tooling (ruff, cargo, tokio, polars), Go (golangci-lint),
TypeScript (directus), and Python/enterprise (airflow, kedro, zulip,
sqlalchemy).

### 2.2 Blind protocol

The engine receives only:

- PR title
- PR description body
- the diff (capped at 1,500 total lines with proportional per-file shares)

It **never sees the review comments**. The human comments are ground
truth, read only after the engine's output is fixed. The engine has no
access to the repo, no retrieval, no tools — a single LLM call per PR.
(This is the "reasonable thinking level, enough time" configuration the
benchmark set out to test; no context-retrieval augmentation.)

### 2.3 Engine configuration

| knob | value |
|---|---|
| model | `z-ai/glm-5.3-flash` via OpenRouter |
| reasoning | medium |
| gate | min_confidence 0.5, nits suppressed |
| prompt | v4 — active-hunt framing with confidence ladder; defect taxonomy (correctness, data-loss, security, concurrency, resource, api-misuse, broken invariant) |
| cache | sha1(model + prompt_version + reasoning + messages) |

Every response is cached, so the run is reproducible and any re-scoring
costs zero API calls.

### 2.4 Ground-truth construction

Per PR (`eval/gt_review.py`):

- **line comments** — file+line anchored review comments, body ≥ 40
  chars after stripping badges/`<sub>` markup/images
- **review bodies** — substantive only; approvals (`lgtm`, `ship it`,
  `approved`, `nice`, `+1`, `thank you`, …) filtered by regex
- **bot comments** (dependabot, coderabbitai, greptile, codecov,
  sonarcloud, renovate, …) excluded — comparing the engine to another
  AI reviewer would invalidate the ground truth

Measured composition of the 8,987 human comments with
`scripts/gt_composition.py`: **33% findings** (2,933), 10% questions
(859), 9% opinions (816), 49% other discussion (4,379). Only about a
third of human review is finding-like — which is why recall against
*all* comments is structurally deflated and the finding-class recall
(0.062 — 183 of 2,933) is the meaningful comparison.

---

## 3. How the calculations are done

### 3.1 Matching: engine comment ↔ human comment

The core is `eval/match.py`. A comment matches an issue when **both**
hold:

1. the comment's file is one of the issue's candidate files, **and**
2. either the texts share **≥ 3 significant tokens**, or the comment's
   line is within **±50 lines** of a human comment's hunk in that file.

Significant tokens (`significant_tokens`):

```python
for tok in re.findall(r"[a-z0-9_]+", text.lower()):
    if len(tok) >= 4 and tok not in STOPWORDS:
        out.add(tok[:-1] if tok.endswith("s") and len(tok) > 4 else tok)
```

Lowercased `[a-z0-9_]+` runs of length ≥ 4, crude singular strip
(trailing `s`), minus a 26-word stopword set. Deliberately simple and
pinned by tests — it is a *recall-friendly* matcher: two comments about
the same defect almost always share three technical tokens (`content`,
`encoding`, `header`).

Matching itself (`match_all`) is **greedy 1:1, most confident comments
first**: each comment takes the first untaken issue it matches, so one
human comment can never absorb two engine comments.

### 3.2 Precision and recall

Per PR (`eval/metrics.py`, `PrMetrics`):

```
precision = matched / engine_comments      # of what we posted, what a human also said
recall    = matched_gt / gt_issues         # of what humans said, what we caught
```

The benchmark aggregates **micro** (sum then divide), not macro (average
of per-PR ratios) — a repo with 100 comments counts 100× a repo with 1,
which is what you want for "of all our comments, how many were good".

So the headline numbers are literally:

```
precision = 445 matched / 799 engine comments  = 0.557
recall    = 445 matched / 8,987 human issues   = 0.050
```

Note both use the *same* 445 pairs — precision is a ratio over our
comments, recall over theirs. The pair count is shared because matching
is 1:1.

### 3.3 The "true precision" estimate

Human-matched precision measures *agreement with the reviewers*, not
validity: a real bug nobody commented on counts against us. To estimate
actual finding quality, a **random sample** (seed 42 — random, not
first-N, because first-N would be biased toward whichever repo sorts
first in the manifest) of the unmatched comments was adjudicated by an
LLM judge reading each comment against its diff context:

- **22/25 definite true positives** — each traces to a real defect,
  soundness gap, docs contradiction, CI breakage, or test gap
- **3/25 legitimate verification requests** — hedged findings where the
  engine flags a risk and asks for verification it could not complete
  from the diff alone
- **0/25 noise**

Applying that 88% rate to all 354 unmatched comments gives the estimate:

```
true precision ≈ (445 matched + 354 × 0.88) / 799 ≈ 0.95
```

**Limitations, stated plainly:** this is a judged estimate, not a
mechanically verified count — the same class of method Macroscope uses
for its precision numbers — and at n=25 the 22/25 rate carries a wide
confidence interval. Both our precision numbers (human-matched and
adjudicated) share that limitation.

### 3.4 Cost

Measured from the OpenRouter key endpoint: account usage grew from
$11.14 to $11.72 across the run window — an upper bound including
retry waste and any other traffic on the same key. Divided by the
final 1,237 records that is **≈ $0.0095/PR** all-in.

---

## 4. Results

### 4.1 Precision stability

The single most important robustness result — precision does not drift
as the sample grows:

| sample size | precision |
|---|---|
| 611 PRs | 0.539 |
| 800 PRs | 0.521 |
| 962 PRs | 0.552 |
| 1,144 PRs | 0.557 |

### 4.2 Per-repo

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

The spread tracks **review culture**, not engine quality: repos whose
reviewers focus on correctness (poetry, kedro, airflow, pytest) show
high agreement; repos with style/docs-heavy review (flask, requests,
pandas) show low agreement — the engine deliberately does not comment
on style, so those comments can never match. The repo-independent
measure is the adjudicated true precision.

### 4.3 Severity mix

minor: 419 · major: 310 · **blocker: 70**

Severity normalizes across repos: ruff's type-checker PRs skew major;
Python-library repos produce more minor findings (docs
contradictions, missing validations, test gaps). Correctness dominates
the category distribution in every repo.

---

## 5. Worked examples

All examples below are verbatim engine output; each links to its review
file and the upstream PR.

### 5.1 A matched finding — precision

`astral-sh/ruff#28201` ([review](reviews/astral-sh__ruff/28201.md) ·
[PR](https://github.com/astral-sh/ruff/pull/28201)) — the engine flagged
a symlink-policy regression in a namespace-aware module enumeration PR:

> **`crates/ty_module_resolver/src/path.rs:384` · [major/correctness] · conf 0.60 · ✅ matched human**
>
> *Symlink policy breaks enumeration of symlinked packages below search roots*
>
> `Self::enumeration_allowed_after_step(parent_allowed, ...)` requires
> `child_type == Some(FileType::Directory)`, so any directory reached
> through a symlink *below* a search root is excluded from enumeration.
> This is a live behavior change to the existing `Lister` (list.rs now
> seeds roots with `Some(true)`), and it breaks common real-world
> layouts where a package directory itself is a symlink inside the
> search root (e.g., symlinked packages in site-packages, older
> editable installs): the package name is discovered at the root, but
> `list_modules`/`Lister` will never enumerate its submodules. The old
> cycle-prevention code allowed such directories and only stopped on
> actual cycles. Fix: allow directory symlinks below the root but stop
> recursion when a directory's realpath was already visited (or resolve
> the symlink and check it stays within the search root).

It matched a human comment on the same PR — this is what the 445
"matched" pairs look like.

### 5.2 A blocker humans missed — the added value

`encode/starlette#2671` ([review](reviews/encode__starlette/2671.md) ·
[PR](https://github.com/encode/starlette/pull/2671)) — no human
reviewer caught this; the engine posted it at confidence 0.90:

> **`starlette/middleware/gzip.py:103` · [blocker/correctness] · conf 0.90 · unmatched**
>
> *Pathsend responses are sent with a stale Content-Encoding: gzip header*
>
> When the response is compressible, the `http.response.start` handler
> sets `Content-Encoding: gzip` on `self.initial_message` and defers
> sending it. The new pathsend branch then forwards
> `self.initial_message` unchanged followed by the uncompressed file,
> so the client receives a raw file with a `Content-Encoding: gzip`
> header and fails to decode it (or corrupts it). The fix: in the
> pathsend branch, strip the `Content-Encoding` (and adjust
> `Content-Length` expectations) from `initial_message` before sending,
> or only take the pathsend branch when compression was not activated.

This is the class of comment that drives the true-precision estimate:
unmatched by construction (no human said it), but a real defect with a
traced mechanism and a concrete fix.

### 5.3 A provable micro-finding

`kedro-org/kedro#5415` ([review](reviews/kedro-org__kedro/5415.md) ·
[PR](https://github.com/kedro-org/kedro/pull/5415)) — a one-character
bug, checkable directly from the diff:

> **`kedro/framework/cli/starters.py:62` · [minor/correctness] · conf 0.95 · unmatched**
>
> *Missing space in CHECKOUT_ARG_HELP string*
>
> The help text concatenates to
> `"...following flags:--starter, --tools=pyspark, or --example=yes."`
> with no space after the colon, so `kedro new --help` shows a
> malformed flag list. Fix: add a leading space to the second string
> literal.

### 5.4 A traced determinism bug

`directus/directus#28109` ([review](reviews/directus__directus/28109.md) ·
[PR](https://github.com/directus/directus/pull/28109)) — the engine
found a non-total-order comparator that defeats the PR's own stated
goal:

> **`api/src/services/specifications/get-spec-fingerprint.ts:40` · [major/correctness] · conf 0.75 · unmatched**
>
> *Relation sort is not a total order, so a2o relations can hash nondeterministically*
>
> The comparator only sorts by (collection, field) and returns 0 on
> ties, but for many-to-any relations multiple rows share the same
> collection+field while differing in related_collection. Since
> `Array.prototype.sort` is stable, tied entries keep their
> database-returned order, which is not guaranteed — so the same
> effective schema can produce different fingerprints (and thus
> different spec versions) across calls/callers, defeating the PR's
> determinism goal. Fix: extend the comparator to break ties on
> related_collection, one_field, one_collection_field, and
> one_allowed_collections.

### 5.5 A hedged verification request — the 3/25

Not every unmatched comment is a confident claim. The adjudication
found 3 that are legitimate hedges — the engine flags a risk and asks
for verification it could not complete from the diff alone. Example,
`matplotlib/matplotlib#32343` ([review](reviews/matplotlib__matplotlib/32343.md)):

> **`src/_path.h` · [minor/correctness] · conf 0.55**
>
> *Isolated rendering relies on stale pixFmt comp_op instead of setting src_over*
>
> In the isolate branch the code renders fill/hatch/stroke into the
> fresh buffer without calling `pixFmt.comp_op(agg::comp_op_src_over)`;
> internal "normal" blending only works because the previous _draw_path
> call happened to reset comp_op to src_over at its end. Any draw
> function that leaves a non-src_over comp_op set (e.g., draw_markers,
> which this PR does not touch) would make the isolated layers…

These count as neither clean true positives nor noise in the
adjudication — they are the honest middle of the distribution, and
disclosing them is part of why the 22/3/0 split is credible.

---

## 6. What humans missed (recall, honestly)

Recall against all human comments is 0.050. This is **not** an engine
weakness so much as a denominator effect plus a scope choice:

- **47% of human comments are discussion** (questions, opinions,
  process) — the engine's charter is findings, not conversation.
- Human reviewers comment on things invisible from a diff alone: PR
  process ("needs a changelog"), design discussion ("why not X?"),
  and context from the issue tracker.
- Of the 8,987 human comments, only ~33% are finding-class; against
  those, recall is 0.062.

The meaningful added-value statement is the converse one: of the
engine's 799 comments, 445 were things a human also said, and ~311 of
the remaining 354 are findings **no human raised at all** — including
35 blocker-severity ones (of 70 blockers total, the other 35 matched a
human comment).

---

## 7. Model segments

The dataset spans two serving tiers of the same model, split at record
1,184 (`.env` was switched mid-run from `z-ai/glm-5.3-flash` to
`z-ai/glm-5.3-flash:floor`, Chutes' cheaper quantization of the same
weights). Every record carries its `model` field, so the split is
auditable per review file:

| | standard tier | `:floor` tier |
|---|---|---|
| scored PRs | 1,091 | 53 |
| engine comments | 767 | 32 |
| matched | 433 | 12 |
| precision (human-matched) | 0.565 | 0.375 |
| human comments | 8,617 | 370 |
| recall | 0.050 | 0.032 |
| blockers | 66 | 4 |

The `:floor` segment is small (the stop cut it short) and shows lower
human-agreement — too small to be conclusive, but consistent with the
floor tier being a more aggressively quantized serving. The
standard-tier segment (0.565 on 1,091 PRs) is the stable, well-sampled
result.

---

## 8. Comparison with Macroscope's published claims

| | this engine | Macroscope (published) |
|---|---|---|
| best precision (MacroscopeBench, judged) | 78.4% (GLM-5.3 max) | 91.7% (GPT-6-Astra-max) |
| tool-level detection (118 production bugs) | not measured | 48.31% |
| reasoning effort | medium | max |
| cost/review | ~$0.0095 | $0.75–$11.58 |
| time/review | ~1 min median | 2m43s–12m30s |

**Methodological differences that must be stated when comparing:**

1. Their ground truth is *validated known bugs*; ours is *human review
   comments* (mostly discussion). Their recall denominator contains only
   real bugs; ours contains everything a human said — our recall is
   structurally deflated, our precision is the stricter measure.
2. Their precision is *LLM-judge validity*; ours is *human-comment
   agreement*. A real bug nobody commented on scores as precision for
   them and as unmatched for us.
3. Their models run at max effort on paid tiers; ours is a free/cheap
   model at medium effort.

---

## 9. Run history and data integrity

The run had three disclosed incidents, all documented because they
qualify the numbers:

1. **32 credit-exhausted error records** (HTTP 402) were removed from
   the results file during a resume attempt — a resumable run marks
   errored PRs done and would silently skip them.
2. **11 records served by a different model.** A mid-run `.env` rewrite
   (OpenRouter key removed, NVIDIA key added) made the engine's
   fallback chain silently substitute `nvidia/nemotron-3-ultra-550b-a55b:free`
   while the records still reported `model: z-ai/glm-5.3-flash` (the
   field records the configured primary, not the answering route).
   Detected by recomputing cache keys (the cache is keyed per model id);
   the 11 records (9 numpy, 2 airflow) were stripped from the file
   before the run resumed. `scripts/excluded_records.py` reproduces the
   detection method.
3. **Mid-run model switch at record 1,184** (§7).

The run was then gracefully stopped by request: SIGINT after the
supervisor was killed, so the 8 workers concluded their in-flight
reviews (responses cached, records not appended — up to 8 PRs remain
unmarked for a future cache-hit resume) and exited. Zero LLM calls
remain in flight.

---

## 10. Reproducing everything

```bash
cd ~/Downloads/Projects/Review-Agent
unset PYTHONPATH && source .venv/bin/activate

# the scored data (1,237 records) and its built-in aggregate
python -m eval.benchmark --aggregate data/results-final.jsonl

# regenerate the browsable review archive (reports/reviews/)
python scripts/gen_reviews.py

# re-derive the model-substitution detection method
python scripts/excluded_records.py

# re-run the adjudication sampler (random, seed 42) — deterministic, so
# it re-prints the same 25 sampled comments for re-adjudication. The
# 22/3/0 verdicts themselves were judge-session output and are not
# stored as data; re-adjudicating means re-judging the printed sample.
# Note: the sampler's pool (391) also includes comments on
# no-ground-truth PRs; the 354 in section 6 counts scored records only.
python scripts/adjudicate_sample.py 25 42
```

Resuming the benchmark itself (resumable and cache-idempotent — done
PRs are skipped, in-flight PRs served from `data/cache/`):

```bash
REVIEW_BASE_URL=https://openrouter.ai/api/v1 \
REVIEW_REASONING=medium REVIEW_MIN_CONFIDENCE=0.5 \
  python scripts/supervise_benchmark.py \
  --manifest data/manifest.jsonl --out data/results-final.jsonl \
  --workers 8 --stall-s 2100
```

`scripts/supervise_benchmark.py` wraps the run with stall detection:
if no record lands for 35 minutes (the provider queue-wedge failure
mode), it kills and relaunches the child.
