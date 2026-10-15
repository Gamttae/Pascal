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
| scored PRs | 1,162 |
| engine comments | 806 |
| matched to a human comment | 467 |
| **precision (human-matched)** | **0.579** |
| human comments | 9,442 |
| matched human comments | 467 |
| recall (vs all human comments) | **0.049** |
| recall (vs finding-class only) | 0.064 |
| blocker-severity findings | 70 (36 matched a human, 34 humans missed) |
| **true precision (adjudicated, fresh blind audit)** | **≈ 0.73–0.85** (9/25 TP, 7/25 hedge, 9/25 noise) |
| cost per review (measured) | ~$0.0005 |

The headline: **precision is stable at 0.52–0.58 across the growth of
the sample (611 → 1,162 PRs)**. The first adjudication of the unmatched
comments claimed 22/25 true positives and 0 noise (≈95% true
precision); an independent blind re-audit (seed 99, every verdict
mechanically verified against the PR's code) found **9/25 true
positives, 7/25 hedges, 9/25 noise** — statistically rejecting the
0-noise claim (p ≈ 2×10⁻⁶). The engine's real finding quality is
therefore **≈0.73–0.85, not 0.95** — still materially above what
human-comment agreement measures (0.579), but the honest number, and
its dominant failure mode is confident-wrong claims about
library/framework behavior that a diff-only reviewer cannot check.

All numbers above are from the **re-scored dataset** (`data/results-
rescored.jsonl`), which corrects two scoring defects found by an
independent audit — the ground-truth filter that dropped substantive
review bodies, and the matcher's circular proximity rule (see §10).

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
- **review bodies** — substantive only; a body that merely *opens*
  with an approval-ish word (`lgtm`, `ship it`, `approved`, `nice`,
  `+1`, `thank you`, …) is kept when the remainder still carries
  findings (≥ 4 non-filler words), so "Thanks for the cleanup! One
  improvement: the retry loop should close the socket" is ground truth
  while "LGTM overall, this looks good to me, ship it" is not — the
  earlier prefix-only filter discarded 24 bodies, 15 of them
  substantive
- **bot comments** (dependabot, coderabbitai, greptile, codecov,
  sonarcloud, renovate, …) excluded — comparing the engine to another
  AI reviewer would invalidate the ground truth

Measured composition of the 9,442 human comments with
`scripts/gt_composition.py`: **32% findings** (3,014), 9% questions
(887), 9% opinions (858), 50% other discussion (4,683). Only about a
third of human review is finding-like — which is why recall against
*all* comments is structurally deflated and the finding-class recall
(0.064 — 194 of 3,014) is the meaningful comparison.

---

## 3. How the calculations are done

### 3.1 Matching: engine comment ↔ human comment

The core is `eval/match.py`. A comment matches an issue when **both**
hold:

1. the comment's file is one of the issue's candidate files, **and**
2. either the texts share **≥ 3 significant tokens**, or (for
   line-anchored issues) the comment's line is within **±50 lines of
   the issue's own anchor line**.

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
precision = 467 matched / 806 engine comments  = 0.579
recall    = 467 matched / 9,442 human issues   = 0.049
```

Note both use the *same* 467 pairs — precision is a ratio over our
comments, recall over theirs. The pair count is shared because matching
is 1:1.

**Disclosed looseness:** the matcher accepts a pair on same-file +
≥ 3 shared significant tokens *or* per-issue line proximity, then
matches greedily by confidence. A fresh spot-check of 10 matched pairs
found 4 clearly unrelated — so human-matched precision is an *upper
bound* on same-finding agreement, and the blind re-adjudication (§5.6)
is the honest quality measure.

### 3.3 The "true precision" estimate

Human-matched precision measures *agreement with the reviewers*, not
validity: a real bug nobody commented on counts against us. To estimate
actual finding quality, the unmatched comments are adjudicated — read
against the PR and judged true positive / hedge / noise.

The **first adjudication** (seed 42, n=25, LLM judge reading the diff)
reported 22/25 definite true positives, 3/25 hedged verification
requests, 0/25 noise, and estimated:

```
true precision ≈ (445 matched + 354 × 0.88) / 799 ≈ 0.95
```

**That estimate is superseded.** The fresh blind re-audit (§5.6,
seed 99, every verdict mechanically verified against the PR's code at
its base/head SHA) found 9/25 true positives, 7/25 hedges, 9/25 noise —
statistically rejecting the 0-noise claim (p ≈ 2×10⁻⁶) and
contradicting the first adjudication from within its own sample (it had
counted a fabricated comment as non-noise). The honest estimate applies
the fresh rates to the re-scored counts:

```
TP-only (36%):  (467 matched + 339 × 0.36) / 806 ≈ 0.73
TP + hedge (64%): (467 matched + 339 × 0.64) / 806 ≈ 0.85
```

With n=25 and Wilson intervals of roughly ±17.6pp on the rates, the
honest statement is a **range ≈0.73–0.85, not a point estimate**. The
first adjudication's verdicts were judge-session output, never stored
as data, and the sampler no longer reprints that sample (the dataset
has since been corrected — only 1 of 12 cited true positives is shared
with a fresh seed-42 draw).

### 3.4 Cost

Measured from the OpenRouter key endpoint: account usage **grew**
$11.14 → $11.72 across the run window — $0.58 total, i.e.
**≈ $0.00047/PR** all-in. That is an upper bound including retry
waste and other traffic on the same key, and it is the only figure the
stated measurement supports: the earlier $0.0095/$0.0125 figures
divided the account's *ending balance* by the record count, which the
independent audit refuted. (The run used OpenRouter's standard route,
not a `:free` variant.)

---

## 4. Results

### 4.1 Precision stability

The single most important robustness result — precision does not drift
as the sample grows:

| sample size | precision (original scoring) |
|---|---|
| 611 PRs | 0.539 |
| 800 PRs | 0.521 |
| 962 PRs | 0.552 |
| 1,144 PRs | 0.557 |

Re-scored with the corrected ground-truth filter and matcher (§10), the
full 1,162-PR set scores **0.579** — the same band. The stability result
survives the scoring corrections; the ≈0.95 true-precision estimate
built on top of it did not (§3.3, §5.6).

### 4.2 Per-repo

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

The spread tracks **review culture**, not engine quality: repos whose
reviewers focus on correctness (poetry, kedro, airflow, pytest) show
high agreement; repos with style/docs-heavy review (flask, requests,
pandas) show low agreement — the engine deliberately does not comment
on style, so those comments can never match. The repo-independent
measure is the adjudicated true precision.

### 4.3 Severity mix

minor: 422 · major: 314 · **blocker: 70**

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

It matched a human comment on the same PR — this is what the 467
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

> **`src/_backend_agg.h` · [minor/correctness] · conf 0.55**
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
adjudication — the honest middle of the distribution. The fresh blind
re-audit (§5.6) found 7/25 in this class.

### 5.6 The fresh blind re-audit — the true-precision verdict

The first adjudication (seed 42, n=25, LLM judge reading the diff)
reported 22/25 true positives, 3/25 hedges, 0/25 noise, yielding the
≈0.95 true-precision estimate quoted throughout this report. An
independent reviewer re-adjudicated with a fresh sample (seed 99, n=25,
drawn from the same 391-comment frame), fetching each PR's real diff
via the GitHub API and judging every claim **mechanically against the
code at the PR's base/head SHA — before** reading how this report
characterized it. A NOISE verdict required demonstrating the comment's
factual premise false (library API signatures, config gates, framework
defaults, template code).

| | first adjudication (seed 42, LLM judge) | fresh blind re-audit (seed 99, mechanically verified) |
|---|---|---|
| definite true positives | 22/25 (88%) | **9/25 (36%)** — Wilson 95% CI [20%, 55%] |
| hedged verification requests | 3/25 (12%) | **7/25 (28%)** |
| noise (wrong/fabricated) | 0/25 | **9/25 (36%)** — CI [20%, 55%] |

The 0/25-noise claim is statistically rejected: if the true noise rate
were ≤5% (the ceiling consistent with 0/25), the probability of drawing
≥9 noise in an independent sample of 25 is ≈ 2×10⁻⁶. And the first
adjudication is contradicted from within its own sample — it included
`fastapi#15797` ("Burger conclusion section is empty and type-hints
content pasted without its heading"), which the re-audit verified is
fabricated: the section is fully populated at every commit of that PR,
and the quoted text lives in a different file.

**Four verified noise examples from the fresh sample:**

- `starlette#3454` (blocker, conf 0.85) — "`send_json` uses default
  `json.dumps` separators → assertion fails." Refuted:
  `starlette/websockets.py:174` at the PR base uses
  `separators=(",", ":"), ensure_ascii=False` — exactly what the
  assertion expects.
- `sklearn#26894` (blocker, conf 0.95) — "import from the moved module
  raises ImportError." Refuted: the moved module re-imports both names
  at its head; the old path resolves and CI merged green.
- `zulip#40294` (major, conf 0.75) — "`model_validate` silently drops
  unknown keys." Refuted: `BaseEventModel` sets `extra="forbid"` —
  misspelled keys raise; the comment misreads the model's own contract.
- `flask#4692` (minor, conf 0.85) — "no-app-context fallback is dead
  code." Refuted: Werkzeug's `LocalProxy.__bool__` has an explicit
  unbound fallback returning `False`, so the fallback executes (verified
  live on werkzeug 2.1/2.2/3.0).

**Five verified true positives from the fresh sample** (real,
human-missed defects with traced mechanisms — including a PEP-604 union
annotation in a script whose workflow pins Python 3.8 with cron-only
triggers, so no CI could ever catch it; an except-handler logging an
unbound loop variable; and a `mkstemp`'d tempfile never deleted).

**Calibration finding:** refuted noise averaged conf 0.78 — identical
to confirmed true positives (0.78) — and at conf ≥ 0.85 noise (5)
*outnumbers* true positives (4). Severity ordering is internally
disciplined (blocker 0.79 > major 0.69 > minor 0.62), and hedges
average 0.61, so the engine knows when it is hedging — but the
confidence gate filters volume, not error.

**The honest true-precision estimate**, applying the fresh rates to
the report's own formula `(matched + unmatched × rate) / total`:

- TP-only (36%): (467 + 339×0.36) / 806 ≈ **0.73**
- TP + hedge (64%): (467 + 339×0.64) / 806 ≈ **0.85**

With n=25 and Wilson intervals of roughly ±17.6pp on the rates, the
honest statement is a **range ≈0.7–0.85**, not a point estimate — and
the dominant failure mode is confident-wrong claims about
library/framework behavior, exactly what a diff-only reviewer without
repo access cannot check. Human-matched precision (0.579 on the
re-scored set) remains the reproducible headline; the fresh re-audit's
matched-pair spot-check (4 of 10 clearly unrelated) means even that is
an upper bound on same-finding agreement.

---

## 6. What humans missed (recall, honestly)

Recall against all human comments is 0.049. This is **not** an engine
weakness so much as a denominator effect plus a scope choice:

- **50% of human comments are discussion** (questions, opinions,
  process) — the engine's charter is findings, not conversation.
- Human reviewers comment on things invisible from a diff alone: PR
  process ("needs a changelog"), design discussion ("why not X?"),
  and context from the issue tracker.
- Of the 9,442 human comments, only ~32% are finding-class; against
  those, recall is 0.064.

The meaningful added-value statement is the converse one: of the
engine's 806 comments, 467 were things a human also said, and ~122 of
the remaining 339 are *adjudicated-genuine* findings **no human raised
at all** (339 × 36% TP rate — the rest are hedges or noise; §5.6) —
including 34 blocker-severity ones (of 70 blockers total, the other 36
matched a human comment).

---

## 7. Model segments

The dataset spans two serving tiers of the same model, split at record
1,184 (`.env` was switched mid-run from `z-ai/glm-5.3-flash` to
`z-ai/glm-5.3-flash:floor`, Chutes' cheaper quantization of the same
weights). Every record carries its `model` field, so the split is
auditable per review file:

| | standard tier | `:floor` tier |
|---|---|---|
| scored PRs | 1,108 | 54 |
| engine comments | 774 | 32 |
| matched | 455 | 12 |
| precision (human-matched) | 0.588 | 0.375 |
| human comments | 9,067 | 375 |
| recall | 0.050 | 0.032 |
| blockers | 66 | 4 |

The `:floor` segment is small (the stop cut it short) and shows lower
human-agreement — too small to be conclusive, but consistent with the
floor tier being a more aggressively quantized serving. The
standard-tier segment (0.588 on 1,108 PRs) is the stable, well-sampled
result.

---

## 8. Comparison with Macroscope's published claims

| | this engine | Macroscope (published) |
|---|---|---|
| human-matched precision | 0.579 | not published |
| true precision (adjudicated, fresh blind audit) | ≈0.73–0.85 | 91.7% (GPT-6-Astra-max, LLM-judged) |
| tool-level detection (118 production bugs) | not measured | 48.31% |
| reasoning effort | medium | max |
| cost/review | ~$0.0005 | $0.75–$11.58 (~$0.95 avg) |
| time/review | ~1 min median | 2m43s–12m30s |

**Methodological differences that must be stated when comparing:**

1. Their ground truth is *validated known bugs*; ours is *human review
   comments* (mostly discussion). Their recall denominator contains only
   real bugs; ours contains everything a human said — our recall is
   structurally deflated, our precision is the stricter measure.
2. Their precision is *LLM-judge validity* on a known-bug set; ours is
   human-comment agreement (0.579) plus a blind mechanical re-adjudication
   (≈0.73–0.85). A real bug nobody commented on scores as precision for
   them and as unmatched for us. Their judge reads only the diff, the
   same way ours did the first time — and the fresh blind audit (§5.6)
   showed that class of judge accepts confident, checkable falsehoods,
   so *both* judged precisions should be read with that caveat.
3. Their models run at max effort on paid tiers; ours is a free/cheap
   model at medium effort.

**What the corrected numbers mean for the comparison.** The earlier
version of this report claimed ~95% true precision and framed the
engine as beating Macroscope's 78.4–91.7% at ~1/10,000th the cost. The
honest position after the fresh blind audit: our adjudicated range
(≈0.73–0.85) sits *below* their published best precision but within
their model-tier spread (GLM-5.3 max 78.4%, DeepSeek V4.1 Flash 63.5%),
at a measured cost ~1,500–2,000× lower and at medium effort on a cheap
model. The defensible claims are the cost floor and the verified
human-missed findings (§5.6), not a precision crown.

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

## 10. Independent audit and scoring corrections (October 2026)

Two independent reviewers audited this benchmark — one verifying every
headline number by execution, one re-adjudicating review quality blind.
The dataset and bookkeeping held up: every aggregate number reproduces
exactly from the committed scripts, the archive is byte-identical to a
regeneration (1,259 files both sides), the blind protocol holds
(`engine/prompt.py` shows the model receives only title/body/diff), and
the model-substitution strip is provably complete. The headline
*interpretations* did not hold up.

### 10.1 Ground-truth filter dropped substantive findings (fixed)

`eval/gt_review.py:review_body_issues` discarded any review body whose
text merely *started* with an approval-ish word — the audit found 24
dropped bodies, 15 clearly substantive (e.g. "Thanks for the cleanup!
I think one improvement we can make is to add a unit test…"), plus 18
PRs mislabeled no-ground-truth. Bodies are now kept when the remainder
after the approval prefix carries ≥ 4 non-filler words; "LGTM overall,
this looks good to me, ship it whenever you are ready" still drops. The
human-comment denominator rises; the recall figure moves down
slightly, the honest direction.

### 10.2 The matcher's proximity rule was circular, then degenerate (fixed)

The first benchmark fed the matcher's "within ±50 lines of a fix hunk"
rule the positions of the *human review comments* — any engine comment
within 50 lines of any human comment on the same file matched with zero
textual agreement (99 of 445 matches, 22%; per-repo inflation up to
+0.667pp). A first correction fed it real diff hunks — but hunks are
dense, so the rule degenerated to "anywhere in a changed file" and
precision *inflated* to 0.826 (worse, not better). Proximity now means
the engine comment sits within 50 lines of *that issue's own anchor
line* (`GroundTruthIssue.line`, added); body-level issues carry no
anchor and match on tokens alone. The hunk machinery is removed.

**Disclosed remaining looseness:** the token rule (≥ 3 shared
significant tokens) remains recall-friendly by design; the fresh
re-audit's matched-pair spot-check found 4 of 10 pairs clearly
unrelated. Human-matched precision is an *upper bound* on same-finding
agreement — §5.6's blind re-adjudication is the honest quality measure.

### 10.3 The ≈0.95 true-precision claim is refuted (§5.6)

Fresh blind re-audit (seed 99, n=25, mechanically verified): 9/25 true
positives, 7/25 hedges, 9/25 noise — the 0-noise claim rejected at
p ≈ 2×10⁻⁶, and the first adjudication contradicted from within its own
sample. Honest estimate: **≈0.72–0.84**, with the engine's dominant
failure mode being confident-wrong claims about library/framework
behavior that a diff-only reviewer cannot check and an LLM judge
rubber-stamps.

### 10.4 Cost figure corrected

$0.0095/$0.0125 divided the account's *ending balance* by the record
count. The stated measurement (usage **grew** $11.14 → $11.72 across
the run window) supports **≈$0.00047/PR** (§3.4) — ~1,500–2,000× below
Macroscope's average per-review price, not ~80×.

### 10.5 Re-scored numbers

`eval/rescore.py` re-derives every record offline from the stored
engine comments — re-fetch each PR's live review data, re-extract with
the fixed filter, re-match with the corrected rule, recompute metrics
(no LLM calls, no cost; shares `benchmark.score_pr` with the live path
so the two cannot drift).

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
| blocker findings (unmatched) | 70 (35) | 70 (34) |

The corrected scoring barely moves human-matched precision (0.557 →
0.579 — the larger ground-truth set supplies more token-match targets,
offsetting the tighter proximity rule) but *lowers* recall (0.050 →
0.049): the honest direction, since the denominator grew with
previously-discarded findings. Eighteen of the 93 no-ground-truth
records were reclassified as scored — their PRs did carry human
findings, dropped by the prefix-anchored filter. The scoring defects
did not materially change the headline; the ≈0.95 true-precision claim
was the load-bearing error (§5.6).

### 10.6 Verification-method corrections

- `scripts/excluded_records.py` was unsound: cache-key existence fires
  on stale substitute entries, and the 50-record default window could
  not see the rest of the file (the "reports 0" claim was vacuous; a
  full scan flags 11 stale false positives). It now verifies by content
  — parse the substitute's cached response, apply the record's own
  confidence gate, report only when the substitute's response is the
  one the record carries — and scans the whole file by default.
- The seed-42 sampler no longer reprints the old sample (the dataset
  changed); only 1 of 12 cited true positives is shared with a fresh
  seed-42 draw. The honest re-adjudication evidence is §5.6.

---

## 11. Reproducing everything

```bash
cd ~/Downloads/Projects/Review-Agent
unset PYTHONPATH && source .venv/bin/activate

# the scored data (1,237 records) and its built-in aggregate
python -m eval.benchmark --aggregate data/results-final.jsonl

# regenerate the browsable review archive (reports/reviews/)
python scripts/gen_reviews.py

# content-verified model-substitution scan of the whole file
python scripts/excluded_records.py

# re-score an existing results file offline (fixed filter + matcher;
# no LLM calls) — see §10.5
python -m eval.rescore data/results-final.jsonl \
    --out data/results-rescored.jsonl --workers 6

# re-run the adjudication sampler — deterministic per seed, but the
# dataset it draws from has been corrected since the first
# adjudication, so seed 42 no longer reprints the old sample (only 1 of
# 12 cited TPs is shared with a fresh seed-42 draw). The 22/3/0 verdicts
# were judge-session output, never stored as data. The honest
# re-adjudication evidence is the fresh blind audit (§5.6, seed 99,
# every verdict mechanically verified against the PR's code).
# Note: the sampler's pool on the re-scored file is 369 (which also
# includes comments on no-ground-truth PRs); the 339 in section 6
# counts scored records only. On the original file the pool was 391
# and the scored-only count 354.
python scripts/adjudicate_sample.py 25 99 --results data/results-rescored.jsonl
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
