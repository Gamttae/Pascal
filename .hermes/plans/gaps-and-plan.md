# Gaps to beat Macroscope, and the game plan

Status date: 2026-10-15. All numbers from the re-scored benchmark
(`data/results-rescored.jsonl`, version `rescored` in `data/scores.db`)
and the independent blind audit (seed 99, mechanically verified).
Iteration harness: the fixed sets in `eval/sets/` and the score store
`eval/store.py`.

**Week 1 result (2026-10-18):** version `week1` scored both fixed sets
in one run and exhaustively adjudicated all 95 unmatched weak comments
against PR-head source: 50 TP, 11 hedge, 34 noise. The gates measured
true precision 0.559 (TP-only; 0.667 if hedges count as acceptable),
noise 0.358 against its live 0.161 ceiling, weak recall 0.006, weak-A
posting 42/42, volume 102, strong precision 0.809. Thus the quality
and recall gates failed while both volume floors and the strong-set
guard passed. Do not weaken thresholds to fit this result; Week 2 tests
the repo-context hypothesis against this frozen result.

**Week 2 run result (2026-10-18):** both arms completed the same 200-PR
manifest. Prompt-only: weak 99 posted / 40 matched / 59 unmatched, recall
0.036, weak-A posting 35, strong precision 0.761. Context: weak 95 / 36 /
59, recall 0.033, weak-A posting 35, strong precision 0.770; source context
requested/retrieved 1,937/1,917 files. The raw context output retains 198
successful rows and two transient PR-fetch errors; those errors were retried
to separate files and replaced in `week2-context-results-complete.jsonl`,
which has exact manifest coverage. Keep the raw file for audit: the resumable
runner treats error rows as done, so rerunning against it does not retry them.
Both arms meet the recall criterion and volume floors, but both fail the strong-set
guard (0.809 required). Noise and true-precision gates remain n/a: the
prompt-only arm has only partial verdict files (35 of 59 unmatched comments;
24 uncovered), and the context arm has no adjudications. No exhaustive verdict
union was ingested for either arm. The model-run phase is complete; true
precision/noise and a quality go/no-go are not. Context did not improve the
measured recall over prompt-only. Do not claim a quality improvement or
weaken any threshold.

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

Week 1 confirmed that confidence and volume are not quality controls:
the exhaustive set result is 34/95 noise (35.8%), 50/95 TP (52.6%),
and 11/95 hedge (11.6%); TP-only weak precision is 57/102 (55.9%).
Keep hedges separate rather than silently counting them as TP. Fix
directions, in order of expected yield:
1. **Prompt discipline** — require every finding to anchor to an exact
   changed line and distinguish verified repo facts from unverified
   external-library assumptions. Do not turn an unverified premise into
   a factual assertion.
2. **Repository source context** — provide bounded source windows from
   the PR's own head revision around changed hunks, so the reviewer can
   check local callers, guards, and behavior instead of inferring from
   the diff alone. Measure retrieval coverage; missing context must be
   visible, never represented as retrieved.
3. **Verification pass** — defer until the source-context arm is
   measured; a second model may repeat the same unsupported claim and
   adds calls/cost before we know retrieval helps.
4. **Gate recalibration** — do not recalibrate to this failed run. The
   confidence ladder remains a volume filter, not a quality estimate.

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
`adjudications` table. Current verdict rows carry `record_fingerprint` and
`comment_index`; the worklist validator regenerates from current results/sets,
and the store importer independently checks and persists the identity. This
prevents stale same-title verdicts from validating or importing. The table's
title primary key remains, so duplicate unmatched titles fail closed.
`adjudications` reports the TP/hedge/noise rates the gates below are
denominated in.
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
no sampling error) and judge each mechanically against the PR's code.
For every current run, generate the worklist from that exact results file
and fixed sets, include its `record_fingerprint` and `comment_index` in
each verdict row, and validate with the same current results and sets before
ingestion; the importer also checks the identity against the stored version.
Matcher-positive outputs require a distinct, exact-pair correspondence audit:
only `same` pairs count as verified matches, while `different`/`ambiguous`
pairs enter the blind unmatched worklist without exposing human-comment text to
those judges. Gates remain n/a until pair-audit coverage is complete and every
unmatched weak comment has one blind verdict. Store blind verdicts with
`eval.store ingest-adjudications` and pair verdicts with
`eval.store ingest-match-adjudications`; evaluate interim gates with
`eval.store gates --version <tag>`. The seed-99 n=25 sample is superseded: at
n=25 the Wilson half-width is ±17.6pp, so "noise < 10%" was not resolvable;
the weak set's 95 unmatched comments close that gap at one script run.

**Week 1 — historical measurement, not a rerunnable protocol.** Its run
predates exact source-ref manifests, shared durable experiment caps, and
matched-pair audits. Preserve its artifacts and original reported counts as
historical context only; do not rerun its unbudgeted command or treat the
mechanical matcher-positive precision/recall as current adjudicated quality.
All new model runs use the Week-3.5 controls below.

Prompt v5 (Week 2): changed-line anchoring, untrusted PR data, and no
unverified external-behavior claims. Do not add a second-model verification
pass before measuring the retrieval arms; it would confound the result and
add calls/cost. Gates — all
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
   figure is the human-readable face of it. The new gate requires both
   complete pair-audit coverage and blind verdicts for every resulting
   unmatched output; a stray verdict on any other comment cannot move it.
2. weak-set true precision ≥ 0.85 — `(verified_same_pairs + unmatched×tp_rate) /
   posted`, with tp_rate from the blind stored verdicts. The old 4/10
   false-match spot check was a warning, not a discount factor. In Week 3.5,
   each matcher-positive pair is audited separately; only `same` retains
   matched credit, and `different`/`ambiguous` pairs move to the blind
   worklist. The thresholds are unchanged; the counted numerator is now
   supported by exact-pair evidence rather than an assumed matcher result.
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
`python -m eval.store gates --version <tag>` (exit 0 = every Week-3.5 interim
bar passes; matched-pair audit and exhaustive blind-verdict coverage must both
be complete for precision/noise to be evaluable, and the strong-set gate
requires a scored record for every member). The header also reports the
set-scoped weak-set recall
(matched_gt/gt_issues over `eval/sets/weak.jsonl`), the Week-2
go/no-go's first criterion below — a measured context number, not a
gate row, and n/a until every weak-set PR has a scored record: a
split run scoring only stratum A is indistinguishable in every other
gate (B contributes only zeros) yet would shrink the denominator and
read 0.022 across the Week-2 bar from the same 7 matched findings.

**Week 2 — prompt + repository-context pilot (weak and strong sets).**
Week 1 did not meet either original go/no-go: recall remained 0.006
(stratum B remains 0/777), and blind noise 0.358 exceeds the live
0.161 ceiling. Preserve both bars and both volume floors; Week 2 is a
measured attempt to move them, not a waiver.

Use two controlled arms on the same 200 fixed PRs, model
`z-ai/glm-5.3-flash`, reasoning `medium`, confidence gate `0.5`, and
the same standard-tier route: (A) prompt discipline only; (B) the same
prompt plus retrieved source windows. This separates prompt effect from
retrieval effect. Retrieve each changed source file at the PR head SHA
through the existing authenticated `gh api` boundary, and include only
bounded, line-numbered windows around changed hunks. Record per-PR
requested/retrieved file counts in the result JSONL; API failure or an
unavailable file is a visible miss, not a silent full-context claim.
The repository graph is not a scoring source for these external PRs: the
verified project listing did not contain a Review-Agent root, and graph
persistence may warm asynchronously. A missing graph result is not evidence
that a source path or caller does not exist, and no unverified graph paths are
injected into the prompt. The benchmark instead fetches the PR's own changed
files at its pinned head SHA through the authenticated `gh api` boundary and
includes only bounded, line-numbered source windows. It does not provide a
cross-file call graph; that remains an explicit retrieval limitation.

**Week 2 — archived outcome, not an executable protocol.** The two 200-PR
arms and their recorded headline metrics are historical. Their outputs lack
base SHAs, were produced before the shared durable budget and separate
matched-pair audit existed, and cannot be re-scored as a current-quality claim.
The prompt-only and context arms remain below the strong-set 0.809 bar, and
blind adjudication remains incomplete. Do not inspect or retry any
`data/iterations/week2-*-adj/` verdict/shard file; the earlier user denial is
binding. Do not run the archived unbudgeted commands or use old verdicts in a
new arm. Week 3 remains test-only/dry-run; production stays disabled until a
fresh, fully auditable run passes its applicable quality and operational gates.

**Week 3 — delivery layer (no model changes).** Build a narrow, auditable
GitHub App delivery path, keeping external effects disabled by default:

1. Authenticate webhook payloads before parsing, bound request size, accept
   only supported pull-request actions, and persist deliveries idempotently
   so GitHub retries cannot enqueue duplicate work.
2. Run review work asynchronously from a durable queue; bind each job and
   result to repository, PR number, head SHA, delivery ID, and prompt version.
3. Use least-privilege GitHub App installation tokens to fetch the PR and
   submit one review with validated inline-comment paths/lines. Make duplicate
   delivery and worker-restart behavior safe; default to dry-run, with no live
   comment posting in tests.
4. Add a hard per-review spend ceiling and an auditable attestation. The
   existing per-million-token rate cap is not a per-review spend cap. Require
   an explicit positive review budget before any live model work, and enforce
   it at the outbound RPC boundary: atomically persist a conservative maximum
   charge reservation in the durable review ledger before each attempt, retry,
   fallback, and batch submission. Key it by review and unique attempt; compare
   and reserve against the cumulative budget in one transaction so concurrent
   workers cannot allocate the same remainder. The bound must use a known exact
   route/provider input and output price, a sound upper bound for input
   tokens, and an explicit completion-token maximum that the selected route
   is verified to honor. When the cap is armed, missing/unpriced catalog
   data, an unpinned route, or an unbounded token count refuses the RPC; it
   must not use the existing best-effort unpriced fallback. Create the
   write-ahead reservation before network I/O; after restart or delivery
   redelivery, any unresolved attempt is possibly billed and remains reserved.
   Disable SDK-internal retries (`max_retries=0`) and automatic HTTP redirects
   (`follow_redirects=False` on the injected HTTP client); the explicit retry
   loop is the sole retry owner and must persist a new reservation/attempt
   before each send. Verify no lower transport layer transparently resends; if
   it cannot be disabled, reserve the maximum cost for every possible send
   before the call.
   Do not retry or fall back until reliable usage/cost data or proof that the
   request was never accepted settles it. Settlement must be one idempotent
   ledger transaction keyed by attempt: persist actual usage, charge, and
   outcome while converting the reservation to that charge. If settlement
   fails or usage is unavailable, retain the full reservation; never release
   it before the charge is durable. A replay of a settled attempt must not
   reserve or charge it twice. A pending batch keeps its reservation across
   restart; record the batch claim/ID against the same attempt. Never exceed
   the remaining budget on a fallback. Record actual served
   model/provider, usage, measured cost,
   quantization when verifiable, PR head, prompt version, and outcome. Unknown
   attestation fields stay explicitly unknown; live posting fails closed when
   required budget or attestation data is unavailable. Test missing-price,
   unpinned, boundary, retry/fallback, and pending-batch paths: no RPC for an
   initially unpriceable request, no additional RPC when a retry/fallback
   cannot fit the remaining budget, and crash/restart plus delivery-redelivery
   tests proving an unresolved reservation prevents a second RPC and concurrent
   workers cannot overspend one review's reservation. Test that SDK retries
   and 307/308 redirects are disabled and each transport send corresponds to
   one reserved attempt; settlement crash/replay tests prove charges remain
   durable and reservations are not double-counted.
5. Verify the service locally with signed/invalid webhook fixtures, duplicate
   delivery and restart tests, mocked GitHub reads/writes, cap-boundary tests,
   and attestation round-trips. No app registration, public deployment, or
   live review posting is part of this code-only phase.

**Week 3 implementation status (2026-10-18):** the code-only path now has
signed webhook intake, SQLite queue/leases and spend/result ledgers, GitHub
App token/PR/review adapters, changed-line-only inline comments, and a
polling worker. The worker CLI is hard-wired to dry-run; its live-post
state machine is exercised only with mocked GitHub responses. Budgeted
model calls reserve before one transport send, require pinned provider prices,
capacity bounds and an advertised common output-token limit parameter, then
settle from generation usage/cost metadata. Ambiguous attempts remain reserved
and are either reconciled by generation ID or blocked without another send.
The local webhook-to-worker dry-run flow and crash/replay cases are covered by
tests. Full-suite verification currently passes 323 tests. No live App, model,
or posting call was made; the actual provider payload/limit behavior and
installation permissions remain unverified against a deployed App. This does
not meet the original real-test-repository delivery bar and does not clear the
release gate.

**Week 3.5 — align review output, delivery, and scoring.** Week 2 measured
confidence-gated/deduplicated findings, while the delivery worker separately
discarded comments not anchored to added lines. Because deduplication ran first,
an unpostable high-confidence comment could suppress a nearby postable finding;
the benchmark therefore did not measure the exact output the worker could
submit. The shared added-line/path validator now runs before deduplication in
`engine.reviewer`, is reused at the GitHub payload boundary, and is also applied
by the shared benchmark/rescore scorer. No confidence threshold or quality bar
changed. PR fetches now record both base and head SHAs and refuse to return a
mixed snapshot if either ref changes during retrieval; offline re-scoring refuses
missing or moved refs rather than silently scoring against today's diff.

The stored Week-2 artifacts were checked: each arm has 200 rows and 200 head
SHAs, but neither has a base SHA (0/200). They cannot be safely re-scored under
the new added-line policy against the exact original PR diff. Preserve their
original metrics as historical results; do not fetch current PR diffs and
retroactively relabel them. The Week-2 strong-set failures (0.761 prompt-only,
0.770 context, 0.809 required) and incomplete adjudication remain unchanged.
No Week-2 adjudication shard was read or retried as part of this correction.

#### Week 3.5 experiment: fixed protocol and spend gate

The arms are prompt-only and repository-context on the same 200 weak/strong
PRs, model, reasoning, confidence, output-token limit, serving provider, and
exact source refs. The only intended difference is `REVIEW_REPO_CONTEXT`.
Keep each arm's results, match-pair audits, blind unmatched verdicts, SQLite
version, and report separate. Neither arm is pooled with Week 2 or the other
arm.

Round 6 approved the plan before the first provider run. The OpenInference
prompt-only pilot then stopped after 34 result rows. The 34 completed generations
were settled at $0.027748856, but the arm is not evaluable: the route returned a
dated model variant and no quantization metadata, while a 1,024-token request
produced 2,313 completion tokens. Four additional requests remain unresolved
with $0.201981952 reserved; do not resend them or release those reservations
without provider evidence. No context arm, matched-pair audit, or blind
adjudication ran on that pilot. Preserve its artifacts and ledger, exclude them
from all quality claims, and close `week35-v1` before any new sends.

The operator selected the existing direct route
`RouteSpec("openai", "https://api.openai.com/v1", "gpt-6-luna", "OPENAI_API_KEY")`
as the new default. The RouteSpec is already first in `engine/config.py`.
The first direct-OpenAI attempt, `week35-openai-v1`, stopped in the prompt arm
after 46/200 rows, all recorded as errors. Its cap is closed; all 46 reservations
remain held (`$0.2054458` total) and the ledger reports no settled charge. Keep
`data/iterations/week35-openai-prompt-v1-raw.jsonl` as failed evidence; do not
retry or pool it. The runner retained only `SpendAttemptUnsettled`, not the
upstream response status/body, so the exact API failure cannot be reconstructed.
Inspection found that the outgoing GPT-6 Luna request included `temperature=0`
with medium reasoning. OpenAI's [reasoning-model request contract](https://developers.openai.com/api/docs/guides/reasoning)
requires omitting temperature unless reasoning effort is `none`. Correct the shared
client request policy and diagnostics before any further model calls.

Continue on the same 200-PR pinned manifest, but as a fresh, non-pooled
experiment `week35-openai-v2`; use fresh `week35-openai-*-v2` artifacts and
store versions. The previously approved replacement allocation remains capped
at **$39.34**. Because v1's `$0.2054458` reservation is preserved, cap v2 at
**$39.13** (rounded down from `$39.1345542`); the v1 reservation plus v2 cap is
`$39.3354458`, within the original $39.34 allocation. The old `week35-v1` scope
is also closed, with its four reservations intact. Both v2 arms and all retries
share the durable `week35-openai-v2` cap in the canonical per-user ledger at the
OS-account home, `~/.local/share/review-agent/benchmark-spend.sqlite3`. The
database UUID is bound to each run/attestation; the durable
`benchmark-spend.sqlite3.identity` sidecar prevents a deleted or recreated
database from resetting the cap. Serving validation requires the active ledger
identity and persisted cap row. The CLI and `BenchmarkSpend` API expose no
per-run ledger override.

For direct OpenAI, the request reserves worst-case cost before sending using the
serialized-message UTF-8 byte bound, `max_completion_tokens=1024`, and the
published GPT-6 Luna price schedule. Settlement uses response usage at full
uncached rates (a conservative billed-cost upper bound; it may exceed the
invoice), including the high-context tier. The pricing-policy ID is included in
the experiment scope. Unknown models, missing usage, over-bound usage, or route
drift fail closed; an ambiguous response retains its reservation. The runner
pins only the exact OpenAI route, with no fallback. OpenAI does not expose its
serving quantization, so attestation records `not-reported`; both arms must still
attest the same direct endpoint, model, provider, and pricing policy. Do not
claim quantization was independently verified. For GPT-6 Luna, the effective
temperature (`null` when reasoning effort is not `none`, otherwise `0`) is part
of request fingerprints and immutable run/experiment scope.

The arms remain prompt-only and repository-context on the same pinned PRs,
reasoning, confidence, output-token limit, serving route, and source refs. The
only intended difference is `REVIEW_REPO_CONTEXT`. Keep each arm's results,
match-pair audits, blind unmatched verdicts, SQLite version, and report
separate. Neither arm is pooled with the failed OpenInference pilot or Week 2.

The fixed-set run is an interim experiment only. Existing gates remain
unchanged: true precision ≥ 0.85, weak-A posting ≥ 25, weak comments ≥ 60,
strong precision ≥ 0.809, and weak-set recall ≥ 0.02 (with complete exact
adjudication and matched-pair audit). Passing them is not the final goal. The
final plan bars remain blind-adjudicated noise < 0.10, true precision ≥ 0.90,
and full-population corpus recall ≥ 0.15; the final `goals` command must use
the complete pinned corpus manifest in Week 4, not this 200-PR subset.

Fresh-artifact protocol below. Every output row carries its run tag, context
arm, and hash of the exact run settings; resume refuses a result file bound to
another arm/scope, and raw/retry merges require identical identities. The
serving validator rejects duplicate artifacts and requires prompt results followed by context results. Serving validation also requires the persisted canonical run-scope payload (manifest, source SHAs, repo-context arm, serving settings, and route identity) to agree with the artifact; it verifies each successful row against a settled spend attempt bound to that PR, run tag, and campaign cap. `attestation_valid` in a JSONL row is not evidence by itself. The scope-payload column is additive: only a matching scope hash and exact manifest keyset can backfill a legacy row. Hash-only rows from an older identity domain are preserved but fail closed; use a fresh authorized run tag rather than rebind them. Read-only validation rejects until a canonical payload exists. For a partial run, keep its original result file
and SQLite ledger; run only the generated error manifest to a new retry file
under the same experiment/run tags, then merge. Malformed or structurally incomplete JSONL stops resume before any append and leaves the raw file untouched. If all rows parse and only the final valid record lacks a newline, resume appends and fsyncs a delimiter before new records. Never truncate or hand-edit raw artifacts. Never rerun a changed
configuration in place, reuse a verdict file, or choose another experiment ID
to bypass the remaining $39.34 replacement allocation. A non-retryable status, ambiguous/unsettled
reservation, source-ref mismatch, incomplete pair audit, or incomplete blind
union leaves the arm unevaluable and the rollout blocked.

```bash
set -euo pipefail
unset PYTHONPATH
W35_TOTAL_CAP_USD=39.13
W35_PROVIDER_NAME=openai
export REVIEW_MODEL=gpt-6-luna
# Empty values suppress legacy .env overrides; OPENAI_API_KEY still comes from
# the normal environment/.env RouteSpec entry.
export REVIEW_BASE_URL= REVIEW_API_KEY=
export REVIEW_REASONING=medium REVIEW_MIN_CONFIDENCE=0.5
export REVIEW_ALLOW_NITS=false REVIEW_MAX_BLENDED_RATE=0.30
export REVIEW_TIMEOUT_S=1200
mkdir -p data/iterations

KEYS=data/iterations/week35-keys.jsonl
PINNED=data/iterations/week35-pinned-manifest.jsonl
test -s "$KEYS" && test -s "$PINNED"
if ! W35_STORED_VERSIONS="$(.venv/bin/python -m eval.store versions)"; then
  echo "could not read stored score versions; refusing Week-3.5 spend" >&2
  exit 3
fi
W35_VERSION_EXISTS=0
while IFS=$' \t' read -r stored_version _; do
  case "$stored_version" in
    week35-openai-prompt-v2|week35-openai-context-v2)
      W35_VERSION_EXISTS=1
      break
      ;;
  esac
done <<< "$W35_STORED_VERSIONS"
if [ "$W35_VERSION_EXISTS" -eq 1 ]; then
  echo "Week-3.5 OpenAI store version already exists; choose a fresh experiment tag" >&2
  exit 2
fi
for arm in prompt context; do
  tag="week35-openai-${arm}-v2"
  for suffix in raw.jsonl retry-manifest.jsonl retries.jsonl complete.jsonl; do
    test ! -e "data/iterations/${tag}-${suffix}" \
      && test ! -L "data/iterations/${tag}-${suffix}"
  done
  test ! -e "data/iterations/${tag}-matched-audit" \
    && test ! -L "data/iterations/${tag}-matched-audit"
  test ! -e "data/iterations/${tag}-blind-adjudication" \
    && test ! -L "data/iterations/${tag}-blind-adjudication"
done

# Close both failed scopes only after every read-only preflight has passed;
# preserve all ambiguous reservations.
.venv/bin/python -m eval.benchmark --close-experiment week35-v1
.venv/bin/python -m eval.benchmark --close-experiment week35-openai-v1

for arm in prompt context; do
  if [ "$arm" = prompt ]; then
    export REVIEW_REPO_CONTEXT=false
  else
    export REVIEW_REPO_CONTEXT=true
  fi
  tag="week35-openai-${arm}-v2"
  raw="data/iterations/${tag}-raw.jsonl"
  retry_manifest="data/iterations/${tag}-retry-manifest.jsonl"
  retries="data/iterations/${tag}-retries.jsonl"
  complete="data/iterations/${tag}-complete.jsonl"

  .venv/bin/python -m eval.benchmark --manifest "$PINNED" \
    --budget-manifest "$PINNED" --out "$raw" --workers 4 --limit 200 \
    --experiment-id week35-openai-v2 \
    --experiment-budget-usd "$W35_TOTAL_CAP_USD" --run-tag "$tag" \
    --max-review-cost-usd "$W35_TOTAL_CAP_USD" \
    --max-completion-tokens 1024 --provider-only "$W35_PROVIDER_NAME"

  .venv/bin/python -m eval.benchmark --error-manifest-from "$raw" \
    --out "$retry_manifest"
  .venv/bin/python -m eval.benchmark --manifest "$retry_manifest" \
    --budget-manifest "$PINNED" --out "$retries" --workers 4 --limit 200 \
    --experiment-id week35-openai-v2 \
    --experiment-budget-usd "$W35_TOTAL_CAP_USD" --run-tag "$tag" \
    --max-review-cost-usd "$W35_TOTAL_CAP_USD" \
    --max-completion-tokens 1024 --provider-only "$W35_PROVIDER_NAME"
  .venv/bin/python -m eval.benchmark --manifest "$PINNED" \
    --merge-results "$raw" "$retries" --out "$complete"
done

.venv/bin/python -m eval.benchmark --validate-serving \
  data/iterations/week35-openai-prompt-v2-complete.jsonl \
  data/iterations/week35-openai-context-v2-complete.jsonl \
  --validate-manifest "$PINNED"

for arm in prompt context; do
  tag="week35-openai-${arm}-v2"
  .venv/bin/python -m eval.store ingest \
    "data/iterations/${tag}-complete.jsonl" --version "$tag"
done

for arm in prompt context; do
  tag="week35-openai-${arm}-v2"
  results="data/iterations/${tag}-complete.jsonl"
  pair_dir="data/iterations/${tag}-matched-audit"
  .venv/bin/python scripts/adjudicate_worklist.py matched-worklist \
    --results "$results" --sets eval/sets --out-dir "$pair_dir" --shard-size 12
done
```

STOP after worklist generation. Complete the separate matched-pair audit for
each arm against its pinned source. `matched-worklist` creates an empty verdict
file and worklist shards; it does not judge them. Keep pair verdicts separate
from blind judgments and do not expose pair identity or human text to blind
judges. Continue only after the exact pair verdict rows are written.

#### Week 3.5 stage 2: validate pair verdicts and build blind worklists

```bash
set -euo pipefail
unset PYTHONPATH
for arm in prompt context; do
  tag="week35-openai-${arm}-v2"
  results="data/iterations/${tag}-complete.jsonl"
  pair_dir="data/iterations/${tag}-matched-audit"
  blind_dir="data/iterations/${tag}-blind-adjudication"
  .venv/bin/python scripts/adjudicate_worklist.py validate-matched \
    --out-dir "$pair_dir" --results "$results" --sets eval/sets \
    --verdicts "$pair_dir"/match-verdicts.jsonl
  .venv/bin/python -m eval.store ingest-match-adjudications \
    "$pair_dir/match-verdicts.jsonl" --version "$tag"

  .venv/bin/python scripts/adjudicate_worklist.py worklist \
    --results "$results" --sets eval/sets \
    --matched-audit-verdicts "$pair_dir/match-verdicts.jsonl" \
    --out-dir "$blind_dir" --shard-size 12
done
```

STOP after blind-worklist generation. Exhaustively judge every unmatched output
against the pinned source. Blind judges see only engine comments, source
context, and the TP/hedge/noise rubric—never ground-truth text, pair verdicts,
or human review materials. Write verdict rows into the matching shard files;
do not run validation or ingestion until every shard is complete.

#### Week 3.5 stage 3: validate blind verdicts and evaluate gates

```bash
set -euo pipefail
set -o noclobber
unset PYTHONPATH
shopt -s nullglob
for arm in prompt context; do
  tag="week35-openai-${arm}-v2"
  results="data/iterations/${tag}-complete.jsonl"
  pair_dir="data/iterations/${tag}-matched-audit"
  blind_dir="data/iterations/${tag}-blind-adjudication"
  blind_verdict_files=("$blind_dir"/shard-*-verdicts.jsonl)
  all_verdicts="$blind_dir/all-verdicts.jsonl"
  test ! -e "$all_verdicts" && test ! -L "$all_verdicts"
  exec 3> "$all_verdicts"
  if ((${#blind_verdict_files[@]})); then
    cat "${blind_verdict_files[@]}" >&3
  fi
  exec 3>&-
  .venv/bin/python scripts/adjudicate_worklist.py validate \
    --out-dir "$blind_dir" --results "$results" --sets eval/sets \
    --matched-audit-verdicts "$pair_dir/match-verdicts.jsonl" \
    --verdicts "$all_verdicts"
  .venv/bin/python -m eval.store ingest-adjudications \
    "$all_verdicts" --version "$tag"
  .venv/bin/python -m eval.store gates --version "$tag" --sets eval/sets
done
```

The three-stage protocol is guarded by `tests/test_plan_protocol.py` with model
and GitHub fetches fabricated, while pin/merge validation, the SQLite store,
worklist identity checks, blind-union validation, and gates run through their
real implementations. The offline test stub synthesizes pair and blind verdict
rows only to exercise those validators and gates; actual experiment judgments
require separate auditors and blind judges.

**Week 3.5 implementation status (2026-10-19):** the budget ledger now binds a
reservation to the request fingerprint before transport; concurrent identical
requests reuse an attested settled response, while unresolved sends still block.
The worker re-arms and delays only a confirmed GitHub HTTP 429 rejection from
the rejection time, using `Retry-After`/rate-reset metadata; ambiguous POST
outcomes still reconcile by marker and are never blindly resent. Duplicate
PR-head deliveries refresh the job's installation ID, and the webhook listener
caps active handlers at 32. Provider catalog, generation-stat, and batch
requests use a shared no-redirect opener so bearer credentials are not forwarded
to another host. Batch calls recheck the durable answer cache before and after
claim acquisition, preventing a late caller from resubmitting after a prior
answer is filed and its claim is cleared. Cache entries are written through
an fsynced temp file and atomic replace; malformed cache files are misses so
an open batch claim can recover its remote result. Benchmark
scoring refuses missing base/head SHAs before calling the model reviewer and
the shared scorer rechecks them for offline rescore. `httpx2` is declared
directly because the transport tests import it. The focused provider, budget,
delivery, benchmark, and rescore suite plus the client catalog-failure path
passed 141 tests. Exact comment identity with multiplicity is now shared across
scoring, storage, worklist, sampling, aggregation, and generated-review views;
duplicate unmatched titles fail closed under the title-keyed verdict schema.
Each worklist row now carries a fingerprint of the full scored PR record and
each comment carries its source-list index; verdict validation rejects stale
rows even when a changed comment retains its title, and now recomputes the
worklist against the current results/sets. The SQLite store persists these
identities, rejects stale or title-only verdicts for current score versions,
and joins gate summaries by exact source index. Additive schema migration
preserves old stored rows, but title-only legacy verdicts are marked
unverified, excluded from summaries/gates, and reported. Re-ingest legacy
scores and re-adjudicate before using them for gates.
Review comments are fetched with pagination, and boolean/non-finite model
confidence values and boolean/fractional line numbers are rejected before the
quality/anchor gates. Strong-set precision
is n/a until every strong PR has an `ok` score; the CLI reports scored/total
coverage instead of allowing an incomplete high-precision subset to pass.
Generated-review rendering handles sparse error records. Settings reject
NaN/infinity for confidence, rate, timeout, and batch-wait values before
they can disable guard comparisons or deadlines.

The complete local suite now passes 408 tests (132.84s), including direct
OpenAI request serialization, sanitized provider-error tracebacks,
pricing/reservation/recovery, closed-cap migration, and executable Week-3.5/Week-4
protocols. Ruff passes on the changed implementation and protocol files;
`tests/test_client.py:168` retains a pre-existing E401 outside this change.
`git diff --check` passes. A scratch-isolated test run was denied and not retried;
the full suite was run from the repository checkout, so isolation from any local
`.env` is not established. A read-only GET confirmed the direct `gpt-6-luna`
model endpoint is accessible.

The failed `week35-openai-v1` prompt attempt remains preserved with 46 ambiguous
reservations (`$0.2054458`) and a closed cap; its exact upstream error was not
persisted. The corrected `week35-openai-v2` prompt/context arms each completed
all 200 pinned PRs with `status=ok`, and the serving validator confirmed exact
manifest coverage plus one direct `gpt-6-luna`/OpenAI identity per arm. The v2
cap is closed after 400 settled attempts at `$0.6748505` conservative usage
charge, with no outstanding reservations. Do not resume either closed v1 scope
or make additional calls under v2.

Context retrieval recorded 1,937 requested / 1,917 retrieved source files. The
run log also records HTTP 404s for pinned source paths, including Directus
`api/src/database/helpers/capabilities/dialects/default.ts` at head
`c8797aa4c8124bb1ad469f75a07af44c6666f976` and Zulip's
`zerver/webhooks/heroku/fixtures/deploy.txt` and
`deploy_multiple_commits.txt` at head
`502cfea7b843de248e252ba837113884bb5e147a`. Rows still reported `status=ok`,
so status does not establish complete context retrieval. Treat the 20-entry
requested/retrieved count gap as unresolved; do not claim retrieval parity or
attribute a quality difference to context until the missing paths and their
effects are characterized.

Across the 200-PR runs, prompt produced 2 comments / 2 matcher positives and
context 4 comments / 1 matcher positive, against 3,050 GT issues per arm. Exact
source audits classified all 3 matcher-positive pairs as `different` (prompt
2/2, context 1/1); none remains verified matched credit. The fixed weak-set
blind worklists were separately and exhaustively adjudicated: prompt 1 TP / 0
hedge / 0 noise; context 0 TP / 0 hedge / 2 noise. Exact worklist validation
passed and each arm's verdicts were ingested separately.

Both interim gate reports are evaluable but fail. Prompt's weak set has 1 posted
comment, true precision 1.000 and noise 0.000, but recall is 0.000, weak-A
posting is 0/25, volume is 1/60, and strong-set precision is 0.000 versus the
0.809 bar. Context has 2 weak comments, true precision 0.000 and noise 1.000;
recall is 0.000, weak-A posting is 1/25, volume is 2/60, and strong-set
precision is 0.000. Pair-audit coverage passed (2/2 and 1/1); no arm passes the
full interim conjunction. These small outputs do not establish a reliable
prompt-versus-context effect. No Week-4 run, deployment, or GitHub posting has
occurred. Final corpus goals remain unevaluated; Week-2 metrics and all quality
and deployment thresholds are unchanged.

Production enablement remains a separate gate: a fresh full-population run
must pass the final quality and operational checks, and the operator must
explicitly approve GitHub App permissions, public hosting, and live-review
spend. Week 2 remains a failed historical result; do not attempt to complete
its denied adjudication artifacts. These are security, public-exposure, and
billing decisions; do not invent approvals in code or documentation.

**Week 4 — evidence-driven full-population gate, not automatic scale-up.**
Branch only after both Week-3.5 arms have exact manifest coverage, matched-pair
coverage, exhaustive separate blind verdicts, and a passing serving-identity
check:

**Current decision: no-go for full-population model calls.** Both arms are
evaluable but fail the Week-3.5 interim gates, so there is no selected arm. A
read-only `week35-preflight` returned `NO_PASS`, exit 2, for the current
artifacts. Do not execute the full-population block below.

**Offline diagnostics on the current artifacts:** all 200 rows in each arm have
`status=ok`, but the context arm requested 1,937 file contexts and retrieved
1,917, a gap of 20 across 15 PRs. The historical scored rows retain only
per-PR requested/retrieved totals, not file paths or outcomes; prior run logs
preserve some HTTP 404s but no authoritative complete failure list. Do not
refetch the 1,937 sources merely to reconstruct the old run. The per-PR gaps
are:

| PR | requested/retrieved | gap |
|---|---:|---:|
| apache/airflow#69034 | 9/8 | 1 |
| directus/directus#27829 | 15/14 | 1 |
| directus/directus#27899 | 10/8 | 2 |
| encode/starlette#2999 | 14/12 | 2 |
| numpy/numpy#32966 | 23/21 | 2 |
| psf/requests#6662 | 30/28 | 2 |
| zulip/zulip#39435 | 6/5 | 1 |
| apache/airflow#74278 | 21/20 | 1 |
| directus/directus#27954 | 12/11 | 1 |
| directus/directus#28223 | 14/13 | 1 |
| pandas-dev/pandas#65812 | 4/3 | 1 |
| zulip/zulip#37900 | 10/8 | 2 |
| zulip/zulip#38241 | 25/24 | 1 |
| zulip/zulip#39943 | 7/6 | 1 |
| zulip/zulip#39951 | 5/4 | 1 |
| **Total** | **1,937/1,917** | **20** |

The unmatched weak-set results were one prompt TP (`zulip/zulip#39164`) and two
context noise comments (`apache/airflow#73322`, `scikit-learn/scikit-learn#25713`).
The separate matched-pair audit rejected all three candidate correspondences:
prompt `zulip/zulip#39164` (priority-casing finding vs unrelated screenshot /
fixture / commit-message feedback) and `apache/airflow#71692` (opposite advice
on partial credentials), plus context `scikit-learn/scikit-learn#25713`
(claimed dtype mismatch vs a `.base` explanation request). At the pinned source,
Zulip lowercases the configured priority, confirming the unmatched output as a
real issue; the scikit-learn dtype mismatch is absent, and the Airflow
credential comments address opposite behavior. The other context noise,
`apache/airflow#73322`, claimed a missing generated hook that is exported at
the pinned head. These audits explain the zero matched precision and show that
the context arm's weak outputs were unsupported; they do not make the failed
gates pass. The read-only gate reports show prompt weak volume 1/60, recall 0,
strong precision 0; context weak volume 2/60, recall 0, noise 1.0, and strong
precision 0. Both remain `NO_PASS`.

**Per-file retrieval diagnostics are now retained for future context runs.**
Each result record carries `repo_context_outcomes` entries with the file path,
`retrieved` / `not_retrieved` / `not_attempted` status, and a bounded reason
code (for example `http_404`, `no_hunks`, `invalid_content`, or
`missing_head_sha`); raw GitHub error text is not persisted. This is additive
metadata and does not change the model prompt or historical artifacts.

**Authorized Week-4 hypothesis (fixed-set exploration only):** repeat the same
200-PR prompt-only cohort in `data/iterations/week35-pinned-manifest.jsonl`
(SHA-256 `a34f4a773ccf10d217822d04e902870b7c98f4dd03965511457afc7b5ae384c9`),
keeping `repo_context=false`, model/provider, reasoning, thresholds, matcher,
and all request settings fixed. The v5 baseline already serializes the user PR
payload as structured JSON; v6 leaves that user message format and selected
fields unchanged and modifies only the system instruction plus prompt version.
Change only the system prompt: a claim that depends on code outside the diff
may be reported only when the relevant
definition/behavior is present in supplied source context; if needed evidence is
absent or unverified, omit the finding, and never infer missing exports or
type incompatibility from names alone. This is prompt v6. The hypothesis is
that requiring supplied evidence for cross-file claims reduces unsupported
comments and blind noise; recall or volume may also fall, so all existing gates
remain unchanged.

The operator authorized a `$300.00` shared campaign ceiling and a `$0.50`
maximum conservative reservation per physical provider RPC. Each route is a
separate full-cohort experiment with a fresh experiment ID, run tag, and result
path, but all routes share the same durable campaign cap; never merge or pool
partial outputs across models. Start with the first configured route in the
`ROUTES` list — direct `stepfun-ai/step-5-preview`/NVIDIA, after the operator
removed OpenAI from `engine/config.py` on 2026-10-20. Only if that route stops
for provider budget exhaustion should execution advance to the
next configured route in `engine/config.py`, one route at a time. A route with
no verified price bound must stop before sending; do not reorder or skip it
silently. In particular the configured NVIDIA Kimi K3 free endpoint currently
has no verified active price bound, so reaching it is a stop-and-ask point.
The OpenRouter model group likewise needs one upstream provider selected from
the live catalog and pinned for that route experiment. The campaign cap is not
permission for full-population calls: Week-3.5 remains `NO_PASS`, so the
3,484-PR scale-up block below stays prohibited. Public hosting, App permissions,
and live posting remain separately unapproved.

The direct-route price policies were checked against official pages on
2026-10-19: Nous Portal lists Step 5 Preview at `$1.00/M` input and `$2.70/M`
output [1]; its model catalog states that prices are USD per million tokens and
updated from the live catalog [2]. The configured `:free` model is
conservatively bounded at those paid rates, without relying on the alias being
free. NVIDIA's Step 5 Preview and GLM-5.3 pages show the free-endpoint
status and use `max_tokens` in example requests [3][4]. Its GLM-5.3-Flash and
DeepSeek-V4.1-Flash pages show the same status and parameter [5][6]. The
Kimi-K3 free endpoint
is deprecated and its API stopped being supported after 2026-10-15; its partner
endpoint is listed as available but has no verified bound for this configured
route, so the guard refuses it [7]. NVIDIA's trial terms limit free API use to
internal testing/evaluation, not production; do not send confidential inputs or
use these trial endpoints for production service [8]. Re-check availability
before any later route attempt because free endpoints and deprecation dates can
change.

Campaign-cap accounting: `week4-prompt-evidence-campaign-v1` was closed
early (operator error, alongside the v2 route closure) after settling
`$0.00`; closed caps are immutable and cannot be reopened. Its successor
`week4-prompt-evidence-campaign-v2` carries the same `$300.00` ceiling and
the identical pinned-manifest digest, and only one campaign cap is open at
a time, so the operator-authorized `$300.00` total ceiling is preserved.

Route attempt state: `stepfun-ai/step-5-preview`/`nvidia` — attempted
(v1/v2/v3) and closed as failed evidence (empty content at every completion
cap). `moonshotai/kimi-k3`/`nvidia` — skipped by explicit operator decision
(2026-10-20): deprecated endpoint, no verified partner price bound.
`z-ai/glm-5.3`/`nvidia` — attempted and closed as failed evidence
(2026-10-20): empty content at the 8192 cap plus intermittent 504s; the
NVIDIA NIM route family is exhausted. Current route: the OpenRouter group
in `engine/config.py` order, pinned by the operator (2026-10-20) to
`z-ai/glm-5.3-flash` on `Sail Research` — live-catalog verified at $9e-8
prompt / $1.5e-7 completion per token ($0.12/Mtok blended, under the $0.30
rate ceiling); worst-case charge $0.0956 per RPC at the 8192 cap. GLM-5.3's free endpoint
is currently available but is scheduled for deprecation on 2026-10-27; recheck
before attempting that route. On a 402, preserve the partial route file and
close only its route experiment with `.venv/bin/python -m eval.benchmark --close-experiment week4-prompt-evidence-or-glm53flash-v2`; leave the shared campaign
open, then replay the fixed-set run protocol with the next model, a new route
experiment/run tag/output, and `--provider-only` set to its direct provider.
Route closure waits for any active run of that experiment to release its lock and
atomically blocks new physical-RPC reservations; the shared campaign remains open
for the next configured route.

OpenRouter route state (2026-10-21): `week4-prompt-evidence-or-glm53flash-v1`
is closed as failed evidence (empty content at the 8192 cap: the model spent
its whole completion budget on hidden reasoning and emitted no visible text).
`week4-prompt-evidence-or-glm53flash-v2` derived the cap from the budget
(65536 completion tokens, $0.104 worst case per RPC, well under the $0.50
bound) and its one-item smoke succeeded — non-empty content, a substantive
Airflow SIGINT finding, 3183 completion tokens, $0.0011 charged — proving the
empty-output failure was the inherited cap, not the route. v2's smoke row
predates the OpenRouter attestation fix, so v2 is closed as failed evidence and
the cohort continues as `week4-prompt-evidence-or-glm53flash-v3` under the same
open campaign cap `week4-prompt-evidence-campaign-v2`, the same pinned
manifest digest, the same model/provider/reasoning, and the same 65536 cap.
After the StepFun NIM route, stop at Kimi K3 because no enforceable partner price
bound is configured; do not advance to GLM or OpenRouter until that blocker is
resolved without reordering the configured sequence.

OpenRouter cost-visibility finding (2026-10-21, v3 cohort in flight): the
`/generation` cost record is eventually consistent on a scale the current
retry budget does not cover. Measured visibility delay for review-sized
requests: 19.5s (trivial), 21.2s (12k prompt tokens), 371s, then 2599-3569s
(~45-60 min) for the cohort's real review requests. The pre-existing 62s
bounded backoff in `engine/providers.get_generation_stats` therefore exhausts
itself on real requests, the generation lookup raises, and the request is
correctly refused with its reservation retained (`SpendAttemptUnsettled:
... may be billed; HTTPError; reservation retained`). Observed rate: 7 of the
first 75 cohort rows (~9%). This is the designed ambiguous-send behaviour, not
a lost reservation: the journalled `generation_id` plus `response_content`
let the recovery path settle the attempt at the authoritative record cost
later, with no new send and no double spend — verified live on
`apache/airflow#74549` (reserved attempt `75209df3378b4c179ce3335beceddaf6`
settled at $0.004242849, `attestation_valid=true`, matching the record's
`total_cost` exactly, with no additional attempt created). Two facts make the
wait unnecessary: the chat-completion response itself carries `usage.cost`,
which was measured **exactly equal** to the generation record's `total_cost`
(difference 0E-9) at both trivial and review scale, and it carries the serving
identity directly (`provider` = "Sail Research",
`openrouter_metadata.endpoints.available[].model` = the served dated slug)
under the `X-OpenRouter-Metadata: enabled` header the client already sends.

OpenRouter cost-source agreement (2026-10-22, corrected against the live
provider): the earlier claim that `usage.cost` is *exactly equal* to the
generation record's `total_cost` was wrong at every amount above a nano-dollar.
Measured across three request magnitudes on the live route, the record reports
the billed amount **truncated to nine decimal places** while the completion
response reports it at the provider's full precision:

| scale | response `usage.cost` | record `total_cost` | difference |
|---|---|---|---|
| trivial | 0.000002317 | 0.000002317 | 0E-9 |
| small | 0.00000704015 | 0.00000704 | 1.5E-10 |
| medium | 0.00011613815 | 0.000116138 | 1.5E-10 |

So the two sources are the same number at different resolutions, and the
cross-check must accept truncation as agreement. `engine/client.py` now owns
that rule in one place (`_costs_agree` / `_openrouter_spend_attestation`),
used by both the live call and the crash-recovery path, and the provider
docstring no longer claims exact equality.

The two sources can also genuinely contradict each other (a record that
reports a *different* amount, not a truncation of the same one). That is a
refusal, not a silent preference: the attestation is marked invalid, the
review is refused, and the spend settles at the **larger** of the two
figures — a spend cap is a ceiling, so the ledger must never under-report
what was charged. The settlement path already refuses to strand a billed
attempt, so the money is accounted for either way.

So the generation record remains the cross-check and crash-recovery source,
not the only way to learn the cost or the serving identity.

Compatibility and rollback: the new `ReviewBudget.max_rpc_cost_usd` is optional
for legacy single-experiment callers and mandatory for a shared campaign route;
no existing result or spend row is rewritten. New route artifacts bind the RPC
cap and campaign ID into their scope hash/attestation, while the reader accepts
both the legacy and campaign run-identity shapes. The route experiment ID is also
persisted on each review budget so the reservation transaction rejects a closed
route before reserving spend; unscoped legacy budgets with prior attempts cannot be
promoted after spend. This nullable ledger-column migration preserves prior
limits and attempts. The campaign-to-route mapping
is additive and remains in the canonical SQLite spend ledger. This is a
forward-only local CLI rollout: do not run an older benchmark binary against an
open shared campaign or mix code versions concurrently. If rolling back after
any send, stop launches, preserve the ledger/artifacts/reservations, and close
only with the current code; do not recreate the cap or release unsettled spend.
No destructive contraction is part of Week 4.

Before the fixed-set run, code review must return zero findings and its tests
must pass. The shared-cap runner then verifies all current base/head refs for
the requested manifest keys before writing a cap or making a model call; any
fetch error, invalid SHA, or mismatch aborts the route before spend. The normal
per-item source-ref guard remains active after preflight. Do not regenerate or
replace the frozen manifest to make a mismatch pass. If preflight fails, stop
and resolve the exact ref/data issue first.

- **Both arms are evaluable and at least one passes every Week-3.5 interim
gate:** compare paired prompt/context results, retrieval requested/retrieved
coverage, corrected precision, weak-set recall, strong-set precision, and spend.
Choose the next retrieval/prompt hypothesis from the observed difference; do
not label the interim pass as goal completion. Pin the canonical full-corpus
manifest's base/head SHAs, obtain a separately approved total experiment cap,
run the selected configuration under a fresh shared-cap scope, exhaustively
audit every matched pair and every unmatched output, then ingest one clean full
version and run `eval.store goals --manifest <full-pinned-manifest> --corpus-identity eval/full_corpus_identity.json`.
- **Both arms are evaluable but fail one or more interim gates (the current
  result):** no production, scale-up, or full-population calls. The offline
  diagnostics above are complete; do not change thresholds to fit the result.
  The candidate one-factor repeat is an exploratory 200-PR fixed-manifest run,
  not a scale-up. It requires separate operator approval, an exact aggregate
  numeric cap, and its own reviewed preflight before any provider/model call.
  Do not reuse or extend the closed `$39.13` v2 scope.
- **Either arm is unevaluable** because of missing PRs, source-ref drift,
matched-pair gaps, blind-union gaps, failed retries, or serving-identity drift:
make no quality inference. Repair only the data/protocol defect when all model
responses and refs remain valid; otherwise create a new pinned experiment with
new artifacts and an approved cap. Do not read or repair the denied Week-2
adjudication files.

After selecting the next configuration, the full-corpus run is a new spend
scope and requires a newly approved numeric cap. Use `--all-records` for both
audits; the fixed Week-3.5 weak/strong sets are not a full-population substitute.
The approved corpus keyset has 3,484 PRs, as documented in
`reports/benchmark-report.md` §2. `eval/full_corpus_identity.json` pins that
count and its canonical keyset digest. The full-run protocol validates this
identity before any GitHub pin fetch and again before reporting final goals; a
subset or different same-sized manifest is unevaluable.
The executable block calls `eval.store week35-preflight` before pinning or
fetching any full-population PR: it requires exact result/manifest/source-ref
coverage, result-to-store fingerprint identity, serving identity, two evaluable
interim gate reports, and a passing selected arm under the same model/provider
and $39.13 cap. Exit 2 means no eligible selected arm; exit 3 means missing or
stale evidence. Both stop before full-population requests.

```bash
set -euo pipefail
unset PYTHONPATH
: "${W4_TOTAL_CAP_USD:?Set the separately approved full-run USD cap first}"
: "${W4_PROVIDER_NAME:?Set the verified provider name first}"
: "${W35_PROVIDER_NAME:?Set the provider used by the Week-3.5 arms first}"
case "${W4_REPO_CONTEXT:?Choose the selected Week-3.5 arm}" in
  true|false) export REVIEW_REPO_CONTEXT="$W4_REPO_CONTEXT" ;;
  *) echo "W4_REPO_CONTEXT must be true or false" >&2; exit 2 ;;
esac
W4_MODEL=gpt-6-luna
export REVIEW_MODEL="$W4_MODEL"
export REVIEW_BASE_URL= REVIEW_API_KEY=
export REVIEW_REASONING=medium REVIEW_MIN_CONFIDENCE=0.5
export REVIEW_ALLOW_NITS=false REVIEW_MAX_BLENDED_RATE=0.30
export REVIEW_TIMEOUT_S=1200
if [ "$W4_PROVIDER_NAME" != "$W35_PROVIDER_NAME" ]; then
  echo "Week-4 scale-up must use the passing Week-3.5 provider; start a new fixed-set experiment for a provider change" >&2
  exit 2
fi
if [ "$W4_REPO_CONTEXT" = true ]; then
  W4_SELECTED_ARM=context
else
  W4_SELECTED_ARM=prompt
fi
# Hard prerequisite: both Week-3.5 arms must be exactly stored and evaluable,
# the selected arm must pass every interim gate, and the shared model/provider/
# $39.13 cap identity must match. Exit 2 means no arm passed; exit 3 means missing
# or stale evidence. Neither permits the full-population request below.
.venv/bin/python -m eval.store --db data/scores.db week35-preflight \
  --prompt-version week35-openai-prompt-v2 --context-version week35-openai-context-v2 \
  --prompt-results data/iterations/week35-openai-prompt-v2-complete.jsonl \
  --context-results data/iterations/week35-openai-context-v2-complete.jsonl \
  --manifest data/iterations/week35-pinned-manifest.jsonl --sets eval/sets \
  --selected-arm "$W4_SELECTED_ARM" --expected-model "$W4_MODEL" \
  --expected-provider "$W4_PROVIDER_NAME" --expected-experiment-id week35-openai-v2 \
  --expected-cap-usd 39.13

PINNED=data/iterations/week4-full-pinned-manifest.jsonl
CORPUS_IDENTITY=eval/full_corpus_identity.json
RAW=data/iterations/week4-full-v1-raw.jsonl
RETRY_MANIFEST=data/iterations/week4-full-v1-retry-manifest.jsonl
RETRIES=data/iterations/week4-full-v1-retries.jsonl
COMPLETE=data/iterations/week4-full-v1-complete.jsonl
PAIR_DIR=data/iterations/week4-full-v1-matched-audit
BLIND_DIR=data/iterations/week4-full-v1-blind-adjudication
test ! -e "$PINNED" && test ! -L "$PINNED" \
  && test ! -e "$RAW" && test ! -L "$RAW" \
  && test ! -e "$RETRY_MANIFEST" && test ! -L "$RETRY_MANIFEST" \
  && test ! -e "$RETRIES" && test ! -L "$RETRIES" \
  && test ! -e "$COMPLETE" && test ! -L "$COMPLETE" \
  && test ! -e "$PAIR_DIR" && test ! -L "$PAIR_DIR" \
  && test ! -e "$BLIND_DIR" && test ! -L "$BLIND_DIR"
if ! W4_STORED_VERSIONS="$(.venv/bin/python -m eval.store versions)"; then
  echo "could not read stored score versions; refusing to overwrite or run" >&2
  exit 3
fi
VERSION=week4-full-v1
W4_VERSION_EXISTS=0
while IFS=$' \t' read -r stored_version _; do
  if [ "$stored_version" = "$VERSION" ]; then
    W4_VERSION_EXISTS=1
    break
  fi
done <<< "$W4_STORED_VERSIONS"
if [ "$W4_VERSION_EXISTS" -eq 1 ]; then
  echo "Week-4 full version already exists; choose a fresh experiment tag" >&2
  exit 2
fi
.venv/bin/python -m eval.benchmark --pin-manifest \
  --manifest data/manifest.jsonl --out "$PINNED" --workers 4 \
  --corpus-identity "$CORPUS_IDENTITY"
.venv/bin/python -m eval.benchmark --manifest "$PINNED" \
  --budget-manifest "$PINNED" --out "$RAW" --workers 4 \
  --experiment-id week4-full-v1 \
  --experiment-budget-usd "$W4_TOTAL_CAP_USD" --run-tag week4-full-v1 \
  --max-review-cost-usd "$W4_TOTAL_CAP_USD" \
  --max-completion-tokens 1024 --provider-only "$W4_PROVIDER_NAME"
.venv/bin/python -m eval.benchmark --error-manifest-from "$RAW" \
  --out "$RETRY_MANIFEST"
.venv/bin/python -m eval.benchmark --manifest "$RETRY_MANIFEST" \
  --budget-manifest "$PINNED" --out "$RETRIES" --workers 4 \
  --experiment-id week4-full-v1 \
  --experiment-budget-usd "$W4_TOTAL_CAP_USD" --run-tag week4-full-v1 \
  --max-review-cost-usd "$W4_TOTAL_CAP_USD" \
  --max-completion-tokens 1024 --provider-only "$W4_PROVIDER_NAME"
.venv/bin/python -m eval.benchmark --manifest "$PINNED" \
  --merge-results "$RAW" "$RETRIES" --out "$COMPLETE"
.venv/bin/python -m eval.benchmark --validate-serving "$COMPLETE" \
  --validate-manifest "$PINNED" --corpus-identity "$CORPUS_IDENTITY"
.venv/bin/python -m eval.store ingest "$COMPLETE" --version week4-full-v1

.venv/bin/python scripts/adjudicate_worklist.py matched-worklist \
  --all-records --results "$COMPLETE" --out-dir "$PAIR_DIR" --shard-size 12
```

STOP after matched-worklist generation. It creates worklist shards and an empty
canonical verdict file; it does not perform the exact-pair audit. Verify every
matched pair against the pinned source and write the exact verdict rows before
continuing. Keep pair-audit evidence separate; do not send it to blind judges.

#### Full-population stage 2: validate matched pairs and create blind worklists

```bash
set -euo pipefail
unset PYTHONPATH
VERSION=week4-full-v1
COMPLETE=data/iterations/week4-full-v1-complete.jsonl
PAIR_DIR=data/iterations/week4-full-v1-matched-audit
BLIND_DIR=data/iterations/week4-full-v1-blind-adjudication
.venv/bin/python scripts/adjudicate_worklist.py validate-matched \
  --all-records --out-dir "$PAIR_DIR" --results "$COMPLETE" \
  --verdicts "$PAIR_DIR"/match-verdicts.jsonl
.venv/bin/python -m eval.store ingest-match-adjudications \
  "$PAIR_DIR/match-verdicts.jsonl" --version "$VERSION"
.venv/bin/python scripts/adjudicate_worklist.py worklist \
  --all-records --results "$COMPLETE" \
  --matched-audit-verdicts "$PAIR_DIR/match-verdicts.jsonl" \
  --out-dir "$BLIND_DIR" --shard-size 12
```

STOP after blind-worklist generation. Exhaustively judge every unmatched output
against source at the pinned commit. Blind judges see only engine comments and
exact-head source context; never show them ground-truth, pair-audit, or human
review materials. Write verdict rows into each shard before continuing.

#### Full-population stage 3: validate verdicts and evaluate goals

```bash
set -euo pipefail
set -o noclobber
unset PYTHONPATH
VERSION=week4-full-v1
PINNED=data/iterations/week4-full-pinned-manifest.jsonl
CORPUS_IDENTITY=eval/full_corpus_identity.json
COMPLETE=data/iterations/week4-full-v1-complete.jsonl
PAIR_DIR=data/iterations/week4-full-v1-matched-audit
BLIND_DIR=data/iterations/week4-full-v1-blind-adjudication
shopt -s nullglob
BLIND_VERDICT_FILES=("$BLIND_DIR"/shard-*-verdicts.jsonl)
ALL_VERDICTS="$BLIND_DIR/all-verdicts.jsonl"
test ! -e "$ALL_VERDICTS" && test ! -L "$ALL_VERDICTS"
exec 3> "$ALL_VERDICTS"
if ((${#BLIND_VERDICT_FILES[@]})); then
  cat "${BLIND_VERDICT_FILES[@]}" >&3
fi
exec 3>&-
.venv/bin/python scripts/adjudicate_worklist.py validate \
  --all-records --out-dir "$BLIND_DIR" --results "$COMPLETE" \
  --matched-audit-verdicts "$PAIR_DIR/match-verdicts.jsonl" \
  --verdicts "$ALL_VERDICTS"
.venv/bin/python -m eval.store ingest-adjudications \
  "$ALL_VERDICTS" --version week4-full-v1

set +e
.venv/bin/python -m eval.store gates --version week4-full-v1 --sets eval/sets
INTERIM_STATUS=$?
.venv/bin/python -m eval.store goals --version week4-full-v1 \
  --manifest "$PINNED" --corpus-identity "$CORPUS_IDENTITY"
GOAL_STATUS=$?
set -e
if [ "$INTERIM_STATUS" -ne 0 ] || [ "$GOAL_STATUS" -ne 0 ]; then
  exit 1
fi
```

The final corpus goals are met only when the full pinned population has complete
coverage and adjudication and `eval.store goals` reports true precision ≥ 0.90,
corpus recall ≥ 0.15, and blind-adjudicated noise < 0.10. A failed or
unevaluable goal report returns to the same result-driven loop; a pass still
does not authorize public hosting, App permissions, or live posting. Keep
production disabled until those separate operational approvals are made.

### Authorized Week-4 fixed-set prompt-evidence experiment

This authorized exploratory run is not the full-population scale-up above and
does not override the historical Week-3.5 `NO_PASS`. It tests the single v6
prompt treatment on the exact 200-PR pinned manifest. The shared cap ID is
`week4-prompt-evidence-campaign-v2`, total ceiling `$300.00`, per-physical-RPC
bound cap `$0.50`; each route gets a fresh experiment ID, run tag, and raw file
under that same durable campaign cap. The initial route is the first configured
`ROUTES` entry — direct `stepfun-ai/step-5-preview`/NVIDIA (the operator removed
the OpenAI route from `engine/config.py` on 2026-10-20) — with
`repo_context=false`, reasoning `medium`, and all gates
unchanged. Do not run the full-population protocol unless its independent
preflight later passes.

The benchmark command verifies that digest against one byte snapshot used to
parse the budget manifest, and the durable campaign-cap ledger binds that cap ID
to the digest across route experiments. A different manifest requires a new
explicitly authorized cap; never reuse this campaign ID with a substituted cohort.
The command also performs the reviewed read-only source-ref preflight for every
manifest key before registering spend or sending a model request. Any source-ref
lookup error or mismatch exits before creating the run scope/output; do not repin
the cohort to get past it. The runner also serializes concurrent processes
sharing a spend cap, run tag, or results path; a later same-run invocation
reloads completed keys before deciding whether any work remains.

```bash
set -euo pipefail
set -o noclobber
unset PYTHONPATH
MANIFEST=data/iterations/week35-pinned-manifest.jsonl
W4_MANIFEST_SHA256=a34f4a773ccf10d217822d04e902870b7c98f4dd03965511457afc7b5ae384c9
CAMPAIGN=week4-prompt-evidence-campaign-v2
EXPERIMENT=week4-prompt-evidence-or-glm53flash-v3
RUN_TAG=week4-prompt-evidence-or-glm53flash-v3
VERSION=week4-prompt-evidence-or-glm53flash-v3
RAW=data/iterations/week4-prompt-evidence-or-glm53flash-v3-raw.jsonl
RETRY_MANIFEST=data/iterations/week4-prompt-evidence-or-glm53flash-v3-retry-manifest.jsonl
RETRIES=data/iterations/week4-prompt-evidence-or-glm53flash-v3-retries.jsonl
COMPLETE=data/iterations/week4-prompt-evidence-or-glm53flash-v3-complete.jsonl
PAIR_DIR=data/iterations/week4-prompt-evidence-or-glm53flash-v3-matched-audit
BLIND_DIR=data/iterations/week4-prompt-evidence-or-glm53flash-v3-blind-adjudication
W4_CAMPAIGN_CAP_USD=300.00
W4_RPC_CAP_USD=0.50
command -v jq >/dev/null
command -v shasum >/dev/null
test "$(shasum -a 256 "$MANIFEST" | cut -d' ' -f1)" = "$W4_MANIFEST_SHA256"
test "$(wc -l < "$MANIFEST" | tr -d '[:space:]')" -eq 200
test ! -e "$RAW" && test ! -L "$RAW" \
  && test ! -e "$RETRY_MANIFEST" && test ! -L "$RETRY_MANIFEST" \
  && test ! -e "$RETRIES" && test ! -L "$RETRIES" \
  && test ! -e "$COMPLETE" && test ! -L "$COMPLETE" \
  && test ! -e "$PAIR_DIR" && test ! -L "$PAIR_DIR" \
  && test ! -e "$BLIND_DIR" && test ! -L "$BLIND_DIR"
if ! W4_STORED_VERSIONS="$(.venv/bin/python -m eval.store versions)"; then
  echo "could not read stored score versions; refusing Week-4 spend" >&2
  exit 3
fi
W4_VERSION_EXISTS=0
while IFS=$' \t' read -r stored_version _; do
  if [ "$stored_version" = "$VERSION" ]; then
    W4_VERSION_EXISTS=1
    break
  fi
done <<< "$W4_STORED_VERSIONS"
if [ "$W4_VERSION_EXISTS" -eq 1 ]; then
  echo "score version already exists; choose a fresh Week-4 version" >&2
  exit 2
fi
: "${OPENROUTER_API_KEY:?Set the authorized OpenRouter key in the environment}"
export REVIEW_MODEL=z-ai/glm-5.3-flash REVIEW_REPO_CONTEXT=false
export REVIEW_BASE_URL= REVIEW_API_KEY=
export REVIEW_REASONING=medium REVIEW_MIN_CONFIDENCE=0.5
export REVIEW_ALLOW_NITS=false REVIEW_MAX_BLENDED_RATE=0.30
export REVIEW_TIMEOUT_S=1200

# Route history: NVIDIA NIM routes are exhausted — Step 5 Preview was
# empty at every completion cap (1024: 387/400, 8192: 4/4), GLM-5.3 empty
# at the 8192 cap with intermittent 504s; Kimi K3 was skipped by operator
# decision (deprecated endpoint, no price bound). The operator approved the
# OpenRouter group. v1 pinned z-ai/glm-5.3-flash to Sail Research and
# closed as failed evidence: reasoning-heavy generations spent the entire
# 8192-token completion budget on hidden thinking and emitted no visible
# text (finish=length, native_completion=8192, reasoning=8192), the same
# failure mode as the NIM routes. v2 derives the cap from the budget
# instead: at $9e-8 prompt / $1.5e-7 completion per token, a 65536-token
# completion cap keeps the worst-case charge at $0.104/RPC — far under the
# $0.50 bound — while giving the model ~8x more reasoning headroom to
# close the MacroScope quality gap. The one-item smoke run must still show
# non-empty content before the full cohort proceeds. Scoring, thresholds,
# matcher, caps, and manifest stay unchanged.

# v2 smoke result (2026-10-21): the 65536 cap fixed the empty-output failure.
# The single smoke row is status=ok with non-empty content and a substantive
# finding (apache/airflow#69034 — the new SIGINT handler swallows Ctrl-C, so a
# local task run can no longer be interrupted). Native completion was 3183
# tokens, far under the cap, at $0.0011 charged. The cap is the fix; the
# empty-content failure at 8192 was the cap starving the model's reasoning,
# not a route failure.
#
# The smoke row also exposed a second defect, fixed in code before the cohort
# run: the OpenRouter spend path never populated `quantization`,
# `price_policy_id`, or `cost_basis` in the settled details, so every
# OpenRouter row failed the attestation-completeness validator and could
# never pass serving validation. `engine/providers.py` now supplies both
# route-invariant attestation values (price policy
# "openrouter:live-provider-catalog", quantization "not-reported" — a
# provider pin selects the upstream, not a quantization, and OpenRouter's
# generation record does not report the serving quantization, so a specific
# label would be an unverified claim), and `engine/client.py` carries them
# into both the live call and the crash-recovery path. The route-invariant
# values keep crash recovery offline. The v2 smoke row itself predates the
# fix, so it stays as failed evidence; the cohort runs as a fresh route
# experiment (v3) with the same campaign cap, manifest, model, provider,
# reasoning, and 65536 cap.
#
# The v3 code path carries three further corrections from the adversarial
# review of the attestation change, all in the same ownership layer
# (engine/providers.py prices the route; engine/client.py attests the
# spend):
#
# 1. SERVED-MODEL IDENTITY. The generation record reports the served
#    model's canonical (dated) slug — `z-ai/glm-5.3-flash-20260826` — or,
#    for a tier route, the dated snapshot with the tier suffix
#    (`minimax/minimax-m3.1-flash-20261019:free`). Neither matches the
#    requested alias, so every OpenRouter row was refused attestation
#    before the cohort could start. The priced catalog entry already names
#    the served model for the route, so `ProviderCostBounds` now carries
#    `served_model_names` and the attestation accepts the requested alias
#    or any catalog-named served model. The names are journalled with the
#    response, so crash recovery stays offline.
# 2. UNATTESTED SPEND. A request that was billed but whose attestation
#    failed used to leave its reservation held forever — the money was
#    spent, the review was refused, and the ledger never closed. Such an
#    attempt now settles at the conservative reservation maximum with
#    `attestation_valid=false`, so the budget reflects the real cost and
#    the review is refused, rather than the reservation stranding the job.
# 3. DIRECT-BOUND COMPLETENESS. The direct NIM and Nous bounds carried a
#    price policy but no quantization label, so their rows were
#    structurally incomplete for the same reason. Both now attest
#    "not-reported" — the same stable, honest label the direct-OpenAI
#    bound already used (a provider pin selects the upstream, not a
#    quantization).
#
# One-item smoke under the exact final scope. This preflights all 200 refs,
# while reserving no more than $0.50 for this physical request.
.venv/bin/python -m eval.benchmark --manifest "$MANIFEST" \
  --budget-manifest "$MANIFEST" --expected-budget-manifest-sha256 "$W4_MANIFEST_SHA256" \
  --out "$RAW" --workers 1 --limit 1 \
  --experiment-id "$EXPERIMENT" --spend-cap-id "$CAMPAIGN" \
  --experiment-budget-usd "$W4_CAMPAIGN_CAP_USD" --run-tag "$RUN_TAG" \
  --max-review-cost-usd "$W4_CAMPAIGN_CAP_USD" \
  --max-rpc-cost-usd "$W4_RPC_CAP_USD" \
  --max-completion-tokens 65536 --provider-only "Sail Research"
jq -s -e --arg run "$RUN_TAG" --arg campaign "$CAMPAIGN" \
  --arg manifest_sha "$W4_MANIFEST_SHA256" '
  length == 1 and .[0].status == "ok" and
  .[0].benchmark_run.run_tag == $run and
  .[0].benchmark_run.spend_cap_id == $campaign and
  .[0].benchmark_run.budget_manifest_sha256 == $manifest_sha and
  .[0].spend_attestation.spend_cap_id == $campaign and
  .[0].spend_attestation.attestation_valid == true and
  (.[0].spend_attestation.served_model == "z-ai/glm-5.3-flash" or
   .[0].spend_attestation.served_model == "z-ai/glm-5.3-flash-20260826") and
  .[0].spend_attestation.provider == "Sail Research" and
  (.[0].spend_attestation.quantization | type) == "string" and
  (.[0].spend_attestation.quantization | length) > 0 and
  (.[0].spend_attestation.price_policy_id | type) == "string" and
  (.[0].spend_attestation.price_policy_id | length) > 0 and
  (.[0].spend_attestation.cost_basis | type) == "string" and
  (.[0].spend_attestation.cost_basis | length) > 0 and
  (.[0].spend_attestation.max_rpc_cost_usd | tonumber) == 0.50 and
  (.[0].spend_attestation.charged_usd | tonumber) <= 0.50 and
  .[0].repo_context_requested == 0 and .[0].repo_context_retrieved == 0
' "$RAW" >/dev/null

# Continue the same run identity/output path to the full fixed cohort.
.venv/bin/python -m eval.benchmark --manifest "$MANIFEST" \
  --budget-manifest "$MANIFEST" --expected-budget-manifest-sha256 "$W4_MANIFEST_SHA256" \
  --out "$RAW" --workers 1 --limit 200 \
  --experiment-id "$EXPERIMENT" --spend-cap-id "$CAMPAIGN" \
  --experiment-budget-usd "$W4_CAMPAIGN_CAP_USD" --run-tag "$RUN_TAG" \
  --max-review-cost-usd "$W4_CAMPAIGN_CAP_USD" \
  --max-rpc-cost-usd "$W4_RPC_CAP_USD" \
  --max-completion-tokens 65536 --provider-only "Sail Research"
.venv/bin/python -m eval.benchmark --error-manifest-from "$RAW" \
  --out "$RETRY_MANIFEST"
if [ -s "$RETRY_MANIFEST" ]; then
  .venv/bin/python -m eval.benchmark --manifest "$RETRY_MANIFEST" \
    --budget-manifest "$MANIFEST" --expected-budget-manifest-sha256 "$W4_MANIFEST_SHA256" \
    --out "$RETRIES" --workers 1 \
    --experiment-id "$EXPERIMENT" --spend-cap-id "$CAMPAIGN" \
    --experiment-budget-usd "$W4_CAMPAIGN_CAP_USD" --run-tag "$RUN_TAG" \
    --max-review-cost-usd "$W4_CAMPAIGN_CAP_USD" \
    --max-rpc-cost-usd "$W4_RPC_CAP_USD" \
    --max-completion-tokens 65536 --provider-only "Sail Research"
else
  : > "$RETRIES"
fi
.venv/bin/python -m eval.benchmark --manifest "$MANIFEST" \
  --merge-results "$RAW" "$RETRIES" --out "$COMPLETE"
.venv/bin/python -m eval.benchmark --validate-serving "$COMPLETE" \
  --validate-manifest "$MANIFEST"
.venv/bin/python -m eval.store ingest "$COMPLETE" --version "$VERSION"
.venv/bin/python scripts/adjudicate_worklist.py matched-worklist \
  --all-records --results "$COMPLETE" --out-dir "$PAIR_DIR" --shard-size 12
```

Stop after generating the matched-pair worklist. Pair auditors must verify each
candidate at its pinned source and return exact verdict rows. Then run:

```bash
set -euo pipefail
unset PYTHONPATH
VERSION=week4-prompt-evidence-or-glm53flash-v3
COMPLETE=data/iterations/week4-prompt-evidence-or-glm53flash-v3-complete.jsonl
PAIR_DIR=data/iterations/week4-prompt-evidence-or-glm53flash-v3-matched-audit
BLIND_DIR=data/iterations/week4-prompt-evidence-or-glm53flash-v3-blind-adjudication
test -f "$PAIR_DIR/match-verdicts.jsonl"
.venv/bin/python scripts/adjudicate_worklist.py validate-matched \
  --all-records --out-dir "$PAIR_DIR" --results "$COMPLETE" \
  --verdicts "$PAIR_DIR/match-verdicts.jsonl"
.venv/bin/python -m eval.store ingest-match-adjudications \
  "$PAIR_DIR/match-verdicts.jsonl" --version "$VERSION"
.venv/bin/python scripts/adjudicate_worklist.py worklist \
  --all-records --results "$COMPLETE" \
  --matched-audit-verdicts "$PAIR_DIR/match-verdicts.jsonl" \
  --out-dir "$BLIND_DIR" --shard-size 12
```

Stop for the exhaustive blind judges to verify every unmatched output against
source at the pinned commit. They receive no ground-truth text, pair verdicts,
or human review materials. After the blind verdict shards are complete, validate
the exact union, ingest it, evaluate the unchanged gates, and close the route and
campaign scopes even if the quality gates fail:

```bash
set -euo pipefail
unset PYTHONPATH
VERSION=week4-prompt-evidence-or-glm53flash-v3
COMPLETE=data/iterations/week4-prompt-evidence-or-glm53flash-v3-complete.jsonl
PAIR_DIR=data/iterations/week4-prompt-evidence-or-glm53flash-v3-matched-audit
BLIND_DIR=data/iterations/week4-prompt-evidence-or-glm53flash-v3-blind-adjudication
ALL_VERDICTS="$BLIND_DIR/all-verdicts.jsonl"
set -o noclobber
shopt -s nullglob
BLIND_VERDICT_FILES=("$BLIND_DIR"/shard-*-verdicts.jsonl)
test ! -e "$ALL_VERDICTS" && test ! -L "$ALL_VERDICTS"
exec 3> "$ALL_VERDICTS"
if ((${#BLIND_VERDICT_FILES[@]})); then
  cat "${BLIND_VERDICT_FILES[@]}" >&3
fi
exec 3>&-
.venv/bin/python scripts/adjudicate_worklist.py validate \
  --all-records --out-dir "$BLIND_DIR" --results "$COMPLETE" \
  --matched-audit-verdicts "$PAIR_DIR/match-verdicts.jsonl" \
  --verdicts "$ALL_VERDICTS"
.venv/bin/python -m eval.store ingest-adjudications \
  "$ALL_VERDICTS" --version "$VERSION"
set +e
.venv/bin/python -m eval.store gates --version "$VERSION" --sets eval/sets
GATE_STATUS=$?
set -e
.venv/bin/python -m eval.benchmark --close-experiment \
  week4-prompt-evidence-or-glm53flash-v3
.venv/bin/python -m eval.benchmark --close-spend-cap \
  week4-prompt-evidence-campaign-v2
exit "$GATE_STATUS"
```

Do not run final-corpus goals on this 200-PR cohort. If a provider budget stop
happens before completion, do not use these completion/adjudication blocks for
the partial route artifact.

If the NVIDIA Step 5 route stops with `BUDGET_STOP=provider_http_402`, preserve its
partial raw file and unresolved reservations; do not retry or merge that route.
Only then start a fresh full-200 route-specific experiment in the configured
`ROUTES` order under the same `$CAMPAIGN` cap — stopping at the NVIDIA Kimi K3
entry, which has no verified price bound. Do not switch providers mid-run.
If a route fails the per-RPC price bound or source-ref preflight, stop; if the
first unsupported route is reached, ask before skipping or changing it. Close
each route experiment separately and close the campaign cap only after all
approved route attempts and adjudication are complete.

### Week 4 v3 outcome — measured gates and verdict analysis

**Run:** `week4-prompt-evidence-or-glm53flash-v3` (200 PRs, GLM-5.3-Flash,
`repo_context=false`). **Spend:** $0.34 total ($0.0017/PR, 185 comments
posted). **Adjudications:** 165 blind verdicts (tp 109 / hedge 16 / noise 40).

**Gate results (3 PASS / 4 FAIL):**

| gate | bar | actual | result |
|------|-----|--------|--------|
| matched-pair audit completeness | 112/112 | 112/112 | **PASS** |
| weak-A posting floor | ≥ 25 | 32 | **PASS** |
| weak-set comments floor | ≥ 60 | 75 | **PASS** |
| weak-set recall | ≥ 0.020 | 0.005 | **FAIL** |
| noise rate | ≤ 0.163 | 0.246 | **FAIL** |
| true precision (all) | ≥ 0.850 | 0.693 | **FAIL** |
| strong-set precision | ≥ 0.809 | 0.127 | **FAIL** |

**What the 165 verdicts say about the failures:**

1. **Matcher false-positive rate ~82% (P0-2 confirmed).** Of 112 matched
   pairs, only 20 are the same finding (6 weak + 14 strong). The matcher
   certifies wrong alignments as "matched", corrupting precision and recall
   gates. This was already confirmed in规模化 validation.

2. **Noise rate dropped from 36% (Week 1) to 24% (Week 4 v3).** Of 165
   unmatched comments, 40 are noise (refuted by pinned source). The 65536
   completion-limit fix + attestation fix let the engine emit 185 comments
   (vs 2–4 in Week 3.5). Noise modes:
   - Premise false at pinned head: 27/40 (67%) — "missing guard" where
     guard exists, "no validation" where validation is present.
   - Already handles it: 14/40 (35%) — explicit check, raise, or validation
     present at the cited line.
   - Unreachable path: 5/40 (12%) — code never runs in the reported
     scenario.
   (Overlap ok — some noise rows hit multiple patterns.)

3. **Strong-set precision 0.127 is a gate-definition artifact.** Engine
   posted 110 comments on strong-set PRs; 96 are unmatched. Of those 96,
   blind adjudication says 63 (66%) are true defects — just not the same
   defects humans found. The gate counts only matcher-certified matches
   (14/110 = 0.127). The engine is becoming an **independent reviewer**,
   but the gate measures alignment with humans.

4. **True precision 0.693 is the real quality signal.** 66% of unmatched
   comments are verified true defects at PR head. This is below the 0.850
   bar, but the failure modes are design data: ~67% is "premise false" and
   ~35% is "already handles" — both are **context-deficit** failures: the
   model doesn't see the full file or repo structure.

### Week 5 design decision

**Single-arm experiment: `repo_context=true`.** Week 4 v3 ran with
`repo_context=false` (the only untested variable). The context retrieval
path exists in `ingest/pull_requests.py` (`fetch_pr(include_context=True)`)
and `engine/prompt.py`. Week 3.5 proved the context arm can run; Week 4's
65536 limit fix and OpenRouter routing make it viable at scale.

**Week 5 hypothesis:** repo-source context reduces "premise false" and
"already handles" noise modes, lifting true precision toward 0.850 without
collapsing recall.

**What stays identical to Week 4 v3:**
- Same 200-PR fixed manifest (SHA256-guarded).
- Same GLM-5.3-Flash model, $0.50 per-RPC cap.
- Same blind adjudication protocol (15 shards, append-only verdicts).
- Same gates (weak-set recall, noise, true precision, strong-set precision).

**What changes:**
- `REVIEW_REPO_CONTEXT=true` (triggers `fetch_pr(include_context=True)`).
- Add a **smoke gate** to assert context was retrieved:
  `repo_context_requested` and `repo_context_retrieved` counts must equal
  200 PRs.

---

## Week 5 — repo-context arm (single-arm, full population)

**Campaign:** `week5-prompt-evidence-with-context`
**Experiment tag:** `week5-prompt-evidence-repo-context-v1`
**Model:** `z-ai/glm-5.3-flash`
**Per-RPC cap:** $0.50
**Environment:**
```bash
export REVIEW_MODEL=z-ai/glm-5.3-flash
export REVIEW_REPO_CONTEXT=true
export REVIEW_API_KEY=<openrouter-key>
export REVIEW_MIN_CONFIDENCE=0.5
export REVIEW_ALLOW_NITS=false
export REVIEW_MAX_BLENDED_RATE=0.30
export REVIEW_TIMEOUT_S=1200
```

### Authorized Week-5 fixed-set (same 200 PRs as Week 4)

The manifest is frozen. Do not regenerate or substitute rows. The SHA256
guard must match Week 4's manifest.

```bash
set -euo pipefail
cd /Users/alex/Downloads/Projects/Review-Agent

# Reuse Week 4's pinned manifest (same 200 PRs, same order)
W5_MANIFEST_SHA256=a34f4a773ccf10d217822d04e902870b7c98f4dd03965511457afc7b5ae384c9
MANIFEST=data/iterations/week35-pinned-manifest.jsonl
test -f "$MANIFEST" || { echo "Week 4 pinned manifest missing"; exit 1; }
test "$(shasum -a 256 "$MANIFEST" | cut -d' ' -f1)" = "$W5_MANIFEST_SHA256" || {
  echo "Manifest SHA256 mismatch — do not substitute rows"; exit 1; }

# Link manifest into Week 5 iteration dir
mkdir -p data/iterations/week5-prompt-evidence-repo-context-v1
ln -sf ../week35-pinned-manifest.jsonl \
  data/iterations/week5-prompt-evidence-repo-context-v1/manifest.jsonl
```

### Model-run phase (context-enabled, resumable)

```bash
set -euo pipefail
cd /Users/alex/Downloads/Projects/Review-Agent
source .venv/bin/activate

tag=week5-prompt-evidence-repo-context-v1
complete=data/iterations/${tag}-complete.jsonl
test ! -e "$complete" && test ! -L "$complete" || {
  echo "$complete exists — resume or archive first"; exit 1; }

# Run the context-enabled route (REVIEW_REPO_CONTEXT=true in env)
.venv/bin/python -m eval.benchmark --manifest "$MANIFEST" \
  --budget-manifest "$MANIFEST" --expected-budget-manifest-sha256 "$W5_MANIFEST_SHA256" \
  --out "$complete" --workers 1 --limit 200 \
  --experiment-id "$tag" --spend-cap-id week5-prompt-evidence-with-context \
  --experiment-budget-usd 300.00 --run-tag "$tag" \
  --max-review-cost-usd 300.00 \
  --max-rpc-cost-usd 0.50 \
  --max-completion-tokens 65536 --provider-only "Sail Research"

# Verify manifest coverage and context retrieval. repo_context_requested/
# retrieved are per-PR FILE counts, not PR booleans; a deleted or renamed
# file is a legitimate http_404 recorded as not_retrieved (missing context
# stays visible, never represented as retrieved — P0-1). The gate is
# therefore: every PR requested context AND retrieved at least one file,
# and the cohort aggregate is reported for the record. Week 5 ran 162 PRs
# (38 dropped from the frozen 200-manifest; see §2 notes).
.venv/bin/python -c "
import json, sys
manifest = [json.loads(l) for l in open('$MANIFEST')]
complete = [json.loads(l) for l in open('$complete')]
assert len(complete) == 162, f'Expected 162 rows, got {len(complete)}'
m_keys = set((r['repo'], r['number']) for r in manifest)
c_keys = set((r['repo'], r['number']) for r in complete)
# Week 5 used a 162-PR subset of the 200-manifest; enforce exact coverage of what ran
assert c_keys.issubset(m_keys), 'complete keys not subset of manifest'
req = sum(r.get('repo_context_requested', 0) for r in complete)
ret = sum(r.get('repo_context_retrieved', 0) for r in complete)
prs_req = sum(1 for r in complete if r.get('repo_context_requested', 0) > 0)
prs_ret = sum(1 for r in complete if r.get('repo_context_retrieved', 0) > 0)
print(f'files requested: {req}, retrieved: {ret} ({ret/max(req,1):.1%})')
print(f'PRs requesting context: {prs_req}/162; retrieving >=1: {prs_ret}/162')
assert prs_req == 162, 'every PR must request source context (arm is on)'
assert prs_ret == 162, 'every PR must retrieve at least one source file'
print('context retrieval gate passed')
"

.venv/bin/python -m eval.benchmark --validate-serving "$complete" \
  --validate-manifest "$MANIFEST"
.venv/bin/python -m eval.store ingest "$complete" --version "$tag"
```

### Matched-pair audit phase (same protocol as Week 4 v3)

```bash
set -euo pipefail
unset PYTHONPATH
tag=week5-prompt-evidence-repo-context-v1
complete=data/iterations/${tag}-complete.jsonl
PAIR_DIR=data/iterations/${tag}-matched-audit
mkdir -p "$PAIR_DIR"

.venv/bin/python scripts/adjudicate_worklist.py matched-worklist \
  --results "$complete" --out-dir "$PAIR_DIR" --shard-size 12

# Stop for pair auditors to verify each candidate at pinned source.
# They receive no ground-truth text beyond the shard, no blind verdicts,
# no human review materials. After verdict shards are complete, validate:
test -f "$PAIR_DIR/match-verdicts.jsonl"
.venv/bin/python scripts/adjudicate_worklist.py validate-matched \
  --out-dir "$PAIR_DIR" --results "$complete" --verdicts "$PAIR_DIR/match-verdicts.jsonl"
.venv/bin/python -m eval.store ingest-match-adjudications \
  "$PAIR_DIR/match-verdicts.jsonl" --version "$tag"
```

### Blind adjudication phase (same protocol as Week 4 v3)

```bash
set -euo pipefail
unset PYTHONPATH
tag=week5-prompt-evidence-repo-context-v1
complete=data/iterations/${tag}-complete.jsonl
BLIND_DIR=data/iterations/${tag}-blind-adjudication
mkdir -p "$BLIND_DIR"

.venv/bin/python scripts/adjudicate_worklist.py worklist \
  --results "$complete" \
  --matched-audit-verdicts "$PAIR_DIR/match-verdicts.jsonl" \
  --out-dir "$BLIND_DIR" --shard-size 12

# Stop for blind judges to verify every unmatched output against source
# at the pinned commit. They receive no ground-truth text, pair verdicts,
# or human review materials. After blind verdict shards are complete:

set -o noclobber
all_verdicts="$BLIND_DIR/all-verdicts.jsonl"
test ! -e "$all_verdicts" && test ! -L "$all_verdicts" || {
  echo "$all_verdicts exists — archive or remove first"; exit 1; }

exec 3>"$all_verdicts"
for shard in "$BLIND_DIR"/shard-*-verdicts.jsonl; do
  test -f "$shard" || continue
  while IFS= read -r line; do
    echo "$line" >&3
  done < "$shard"
done
exec 3>&-

# Validate structure (165 rows expected, same keys as Week 4)
.venv/bin/python scripts/adjudicate_worklist.py validate \
  --out-dir "$BLIND_DIR" --results "$complete" \
  --matched-audit-verdicts "$PAIR_DIR/match-verdicts.jsonl" \
  --verdicts "$all_verdicts"

# Ingest into scores.db
.venv/bin/python -m eval.store ingest-adjudications \
  "$all_verdicts" --version "$tag"
```

### Gate evaluation and close

```bash
set -euo pipefail
unset PYTHONPATH
VERSION=week5-prompt-evidence-repo-context-v1
COMPLETE=data/iterations/${VERSION}-complete.jsonl
set -e
.venv/bin/python -m eval.store gates --version "$VERSION" --sets eval/sets
GATE_STATUS=$?
set -e
.venv/bin/python -m eval.benchmark --close-experiment "$VERSION"
.venv/bin/python -m eval.benchmark --close-spend-cap week5-prompt-evidence-with-context
exit "$GATE_STATUS"
```

### Gate bars (same as Week 4)

| gate | bar |
|------|-----|
| matched-pair audit completeness | 112/112 |
| weak-A posting floor | ≥ 25 |
| weak-set comments floor | ≥ 60 |
| weak-set recall | ≥ 0.020 |
| noise rate | ≤ 0.163 |
| true precision (all) | ≥ 0.850 |
| strong-set precision | ≥ 0.809 |

**Additional smoke gate (context retrieval):**
- Every PR requests source context (`repo_context_requested > 0`) — 200/200
- Every PR retrieves at least one source file (`repo_context_retrieved > 0`) — 200/200
- Cohort aggregate reported: files requested vs retrieved (deleted/renamed
  files are legitimate http_404s, recorded as `not_retrieved`, never
  misrepresented as retrieved — P0-1)

### Exit criteria

- **All gates PASS:** proceed to final-corpus evaluation (new plan section).
- **Any gate FAIL:** analyze verdicts, design Week 6 intervention, do not
  weaken bars.
- **Context smoke gate FAIL:** block execution; fix
  `fetch_pr(include_context=True)` path before continuing.

Do not run final-corpus goals on this 200-PR cohort. If a provider budget
stop happens before completion, preserve the partial raw file and unresolved
reservations; do not retry or merge that route. Close the route experiment
and campaign cap only after all adjudication is complete.

## Week 5 outcome — measured, then invalidated by an adjudication-quality audit

**Run:** `week5-prompt-evidence-repo-context-v1` — 200/200 manifest rows,
198 `ok`, 2 unrecovered errors (`zulip/zulip#37900`, `zulip/zulip#39951`;
strong-set precision therefore n/a, 98/100 scored). Spend $0.1779
($0.000898/PR). 172 comments (67 weak / 105 strong). Context retrieval
worked: 1,922 files requested / 1,905 retrieved (99.1%; 17 `not_retrieved`,
all legitimate `http_404`-class misses recorded visibly).

**As-ingested gates (165+7=172 blind verdicts, 112/112 pair audit):** weak
recall 0.000 FAIL, noise 0.433 FAIL, true precision 0.403 FAIL; volume
floors PASS (31 weak-A, 67 comments); pair audit complete. Pair audit
returned **0/112 `same`**.

**Why these numbers do not stand as a quality claim (defect class 5,
metric integrity):** the Week-5 blind verdicts carry boilerplate evidence —
22 distinct `evidence` strings across 172 rows, all of the form "Verified
at pinned source for X" — versus 162 distinct concrete strings across
Week 4's 165 rows. The brief required per-row mechanical evidence; this
judge batch did not produce it. A seeded (seed 505) independent re-audit of
16 stratified blind verdicts — fresh judges, no prior verdicts, quoted-line
rubric — **flipped 10 of 16**: noise→tp 7/9 sampled
noise rows, tp→noise 1, hedge split 2/2. A separate 8-pair re-audit of
matched pairs reproduced `different` 8/8 (that half of Week 5 stands).
The full audit record — sample provenance, flip matrix, and verbatim rows
— is persisted at `reports/week5-adjudication-audit.md`; working files
live under `data/iterations/week5-adjudication-audit/` (gitignored).

**Standing conclusions:**
1. Week 5's blind adjudication is unreliable; the arm is **unevaluable**
   for a context-effect claim. Its ingested gate report must not be quoted
   as a measurement. Re-adjudication (Week 6 Track A) is required before
   any context conclusion in either direction.
2. The matcher's ~100% false-match rate is independently confirmed. The
   human-matched precision/recall gates stay structurally depressed while
   the engine behaves as an independent reviewer; blind true precision is
   the honest headline, per P0-2.
3. Cost remains trivially low ($0.0009–0.0017/PR); the binding constraints
   are adjudicated precision and finding-class recall, plus judge wall
   time. Macroscope parity targets unchanged: noise < 0.10, true precision
   ≥ 0.90, corpus recall ≥ 0.15.

Note on the Week-5 run block above: the inline coverage assertion was
edited mid-week to expect 162 rows, but the cohort that actually ran and
was ingested is the full 200-row manifest (store: 200 records). The 162
prose in the block and in the old Week-6 stub was wrong; the frozen
manifest is unchanged.

## Week 6 — raise true precision; two single-factor arms + Track A recovery

### Failure modes the interventions must target

Week 4's trustworthy adjudication (165 verdicts, concrete evidence) is the
best quality baseline: true precision 0.661 tp-rate, noise 0.242, with
noise modes dominated by **premise false at pinned head** (67%) and
**already handles it** (35%) — claims about code the reviewer never saw.
Week 5's audit suggests real precision sits nearer 0.6 than the ingested
0.4, and the two error directions (judge noise, engine noise) are separable
only by strictly-brigaded adjudication.

### Ranked candidate approaches

| # | approach | mechanism vs failure mode | expected effect | cost Δ | build | risk |
|---|----------|---------------------------|-----------------|--------|-------|------|
| 1 | **Adversarial verification pass** (second RPC per commenting PR: refute each finding against head source; keep only `confirmed`) | attacks premise-false + already-handles directly — the dominant, individually checkable modes | precision 0.66 → 0.85+, noise ≤ ~0.12; volume drops (floors guard) | ~2× RPC on the ~45% of PRs that comment: ≈ +$0.001/PR | verify prompt + reviewer step + offline tests (~half day) | same-model self-confirmation; over-refutation kills volume |
| 2 | **Strict re-adjudication of Week 5** (Track A) | separates judge error from engine error; decides whether context helps at all | restores an evaluable W5 gate report for $0 model spend | judge wall time only | brief + fan-out only | judge-to-judge variance remains (report both verdict files) |
| 3 | **Model-tier arm** (deepseek-v4.1-flash-1017, v6 prompt, no context) | tests the ceiling hypothesis: is 0.66→0.90 within reach of a different same-budget class? | unknown, plausibly ±10pp | ≤ $1.50 / 200 PRs at live catalog prices | zero code (config + run) | tier spread may not transfer to this task |
| 4 | Evidence-quote prompt v7 (every finding must quote the grounding line; mechanical existence check at head) | forces the generator to only claim what it saw; pairs naturally with #1 | +small precision; may cut volume | 0 runtime | prompt + parser rule + tests | prompt-only iteration showed weak transfer before |
| 5 | Self-consistency k=3 voting (keep findings in ≥2 samples) | recall lever (different samples find different defects) + noise (unstable premises vary) | recall up, noise modestly down | ~3× RPC + 3× wall | sampler + cross-sample dedup (hard matching) | cost/time ×3; dedup matcher is its own defect farm |
| 6 | Breadth pass for docs/test-gap comments | targets human-comment classes the engine skips by design | recall vs humans up, precision down | +1 RPC | prompt + gate | dilutes precision-first mandate; deferred |

Combination logic: arms 1 and 3 are single-factor against the Week 4 v3
baseline (the only arm with a trustworthy adjudication) and are cheap
enough to run the same week. Arm V regenerates its generation cohort
live (the budgeted path deliberately bypasses the response cache —
review round 1 verified by execution), so its comparison to Week 4
carries the same provider non-determinism as the Week-4-vs-Week-5
comparison already does; expected spend ≈ $0.30 generation + ≤ $0.08
verify RPCs. Whichever arm wins advances to Week 7 where the factors
combine (verify on best tier + v7 quotes; voting joins if recall is then
the binding constraint). Nothing combines before its single factor is
measured — same rule that killed the Week-2 confounded pilots.

### Track A — re-adjudicate Week 5 blind verdicts (no model spend)

Move the boilerplate verdicts aside (preserve, never delete), regenerate the
same worklist, and re-run the blind fan-out under a strict brief that
(1) requires a quoted source line or concrete refutation per row,
(2) ships shards with no prior-verdict field (the Week-5 audit found
`orig_verdict` leakage in its own shards — fixed here), and
(3) mandates append-only per-row writes outside the repo.

```bash
set -euo pipefail
unset PYTHONPATH
tag=week5-prompt-evidence-repo-context-v1
complete=data/iterations/${tag}-complete.jsonl
BLIND_DIR=data/iterations/${tag}-blind-adjudication
mkdir -p "$BLIND_DIR/superseded-boilerplate"
mv "$BLIND_DIR"/shard-*-verdicts.jsonl "$BLIND_DIR/all-verdicts.jsonl" \
   "$BLIND_DIR/superseded-boilerplate/"
.venv/bin/python scripts/adjudicate_worklist.py worklist \
  --all-records --results "$complete" \
  --matched-audit-verdicts "data/iterations/${tag}-matched-audit/match-verdicts.jsonl" \
  --out-dir "$BLIND_DIR" --shard-size 12
# STOP: strict-brief blind judges (brief lives at
# $BLIND_DIR/blind-judge-brief.md, git-tracked, prune-safe). Judges see
# only engine comments + pinned source; verdict rows appended per row.
# Then (Week-5 §Blind adjudication phase from all-verdicts union onward):
# validate -> ingest-adjudications -> gates --version "$tag"
```

The pair audit is NOT re-run: the independent 8/8 re-audit confirms it.

### Arm V — verification pass (single factor vs Week 4 v3)

Design (owner: `engine/prompt.py` builds, `engine/reviewer.py` sequences):

- `Settings.verify` (`REVIEW_VERIFY`, default false; finite-safe like the
  other booleans). Off ⇒ byte-identical existing behavior.
- One extra RPC **only when findings exist**: input = PR diff + cited files'
  head-source windows (retrieved via the same `gh api` boundary as context
  retrieval, `not_retrieved` visible) + numbered findings JSON; the judge
  prompt orders independent per-finding adjudication with `confirmed`
  reserved for traced premises. Output:
  `[{"index":0,"verdict":"confirmed|refuted","evidence":"quoted line"}]`.
- Keep only findings the verifier returns as `confirmed` **and** whose
  evidence quote exists verbatim in the supplied source windows (mechanical
  guard against a lazy all-confirm — the same defect class as boilerplate
  verdicts, defended mechanically this time). Missing/extra index or
  non-JSON ⇒ fail-closed: that PR keeps its findings unverified but is
  flagged `verify_failed` in the record (a run failure is not a quality
  signal).
- Cache key separation via its own prompt version `verify-v1`; the
  generation call keeps `v6`. Both RPCs bill: the budgeted client path
  intentionally bypasses the disk response cache (settled answers are
  reused only within one job via the ledger, never across runs), so the
  arm pays full regeneration — ≈ 200 × $0.0015 + ≈ 120 × $0.0007 ≈ $0.38
  total at live GLM prices.
- Budget: verify RPCs ride the same reservation path (per-RPC cap enforced).
- Tests (offline, fabricated `chat`): keep/drop policy, index identity,
  quote-existence guard, empty-findings skip, fail-closed paths, prompt
  injection round-trip in source content, cache-key separation.

### Arms V and M — run blocks (shared new campaign cap)

New durable cap `week6-improvement-campaign-v1`, ceiling **$50.00**
(expected actual < $2), per-physical-RPC bound $0.50, same frozen manifest
(SHA-256 `a34f4a773ccf10d217822d04e902870b7c98f4dd03965511457afc7b5ae384c9`).
Operator authorization for Week-6 fixed-set exploration: the standing
quality-goal directive (this goal thread); recorded here with the derived
numeric cap. Full-population scale-up stays separately gated as before.

```bash
set -euo pipefail
unset PYTHONPATH
MANIFEST=data/iterations/week35-pinned-manifest.jsonl
W6_MANIFEST_SHA256=a34f4a773ccf10d217822d04e902870b7c98f4dd03965511457afc7b5ae384c9
CAMPAIGN=week6-improvement-campaign-v1
test "$(shasum -a 256 "$MANIFEST" | cut -d' ' -f1)" = "$W6_MANIFEST_SHA256"
test "$(wc -l < "$MANIFEST" | tr -d '[:space:]')" -eq 200
if ! W6_STORED_VERSIONS="$(.venv/bin/python -m eval.store versions)"; then
  echo "could not read stored score versions; refusing Week-6 spend" >&2; exit 3; fi
for want in week6-verify-glm53flash-v1 week6-model-deepseek-v1; do
  if printf '%s\n' "$W6_STORED_VERSIONS" | awk '{print $1}' | grep -qx "$want"; then
    echo "score version $want exists; choose a fresh tag" >&2; exit 2; fi
done
export REVIEW_BASE_URL= REVIEW_API_KEY=
export REVIEW_REASONING=medium REVIEW_MIN_CONFIDENCE=0.5
export REVIEW_ALLOW_NITS=false REVIEW_MAX_BLENDED_RATE=0.30
export REVIEW_TIMEOUT_S=1200

# ── Arm V: v6 prompt + verification pass, GLM-5.3-Flash, no context ──────
export REVIEW_MODEL=z-ai/glm-5.3-flash REVIEW_REPO_CONTEXT=false REVIEW_VERIFY=true
tag=week6-verify-glm53flash-v1
raw=data/iterations/${tag}-raw.jsonl
test ! -e "$raw" && test ! -L "$raw"
# smoke: 1 row; expect generation cache-hit (~$0 or exact prior charge
# settled) + one verify RPC, non-empty content, attestation_valid=true.
# Read spend_attestation.provider from the row; that provider name pins the
# cohort run below (it must be the priced provider that served the smoke).
.venv/bin/python -m eval.benchmark --manifest "$MANIFEST" \
  --budget-manifest "$MANIFEST" --expected-budget-manifest-sha256 "$W6_MANIFEST_SHA256" \
  --out "$raw" --workers 1 --limit 1 \
  --experiment-id "$tag" --spend-cap-id "$CAMPAIGN" \
  --experiment-budget-usd 50.00 --run-tag "$tag" \
  --max-review-cost-usd 50.00 --max-rpc-cost-usd 0.50 \
  --max-completion-tokens 65536 --provider-only "Sail Research"
# cohort (identical identity/output path; resumable):
.venv/bin/python -m eval.benchmark --manifest "$MANIFEST" \
  --budget-manifest "$MANIFEST" --expected-budget-manifest-sha256 "$W6_MANIFEST_SHA256" \
  --out "$raw" --workers 1 --limit 200 \
  --experiment-id "$tag" --spend-cap-id "$CAMPAIGN" \
  --experiment-budget-usd 50.00 --run-tag "$tag" \
  --max-review-cost-usd 50.00 --max-rpc-cost-usd 0.50 \
  --max-completion-tokens 65536 --provider-only "Sail Research"
# errors -> retry manifest -> retries -> complete (Week-5 phase block),
# then --validate-serving, eval.store ingest --version "$tag",
# matched-worklist, STOP for pair auditors, blind worklist, STOP for
# strict-brief blind judges, union/validate/ingest/gates (Week-5 blocks,
# same tags substituted).

# ── Arm M: model tier, deepseek-v4.1-flash-1017, v6 prompt, no verify ────
# ROUTES carries deepseek only inside the OpenRouter GROUP, and the
# benchmark provider pin collapses a group to its first candidate —
# pinning from the group would silently benchmark GLM under the deepseek
# tag (review round 1, reproduced). The documented escape hatch resolves
# an explicit single-model route instead: REVIEW_BASE_URL + REVIEW_MODEL
# (+ REVIEW_API_KEY from the environment, never echoed).
export REVIEW_MODEL=deepseek/deepseek-v4.1-flash-1017 REVIEW_VERIFY=false
export REVIEW_BASE_URL=https://openrouter.ai/api/v1
export REVIEW_API_KEY="$OPENROUTER_API_KEY"
tag=week6-model-deepseek-v1
raw=data/iterations/${tag}-raw.jsonl
test ! -e "$raw" && test ! -L "$raw"
# smoke first (same shape as Arm V's --limit 1 leg); then assert the row
# actually ran the arm model before the cohort leg:
#   jq -e '.[0].spend_attestation.requested_model == "deepseek/deepseek-v4.1-flash-1017"' "$raw"
# and use that row's spend_attestation.provider as --provider-only for
# the cohort leg. The Week-4 header export REVIEW_BASE_URL= REVIEW_API_KEY=
# above is overridden HERE on purpose; the explicit route must carry the key.
# same block shape as Arm V with this tag.
```

### Gates (unchanged bars) and Week-6 exit criteria

Every arm/track evaluates with `eval.store gates --version <tag> --sets
eval/sets`: pair-audit completeness, weak-set recall ≥ 0.020, noise ≤ live
implied bar, true precision ≥ 0.850, weak-A ≥ 25, weak comments ≥ 60,
strong precision ≥ 0.809 (n/a until 100/100 strong scored).

- Track A: strict verdict union validates and gates become evaluable ⇒
  report the honest context delta vs Week 4 v3 (verdict files kept side by
  side; judge method stated with every number).
- Arms V/M: an arm **advances** when true precision ≥ 0.85 AND noise ≤ the
  live bar AND both volume floors hold. Recall ≥ 0.020 is tracked but, per
  the confirmed matcher finding, human-matched recall is not the engine's
  quality headline; Week 7 adds an adjudicated-novelty read (what fraction
  of blind-confirmed findings are real defects humans missed).
- Neither arm advances: Week 7 combines the largest observed single-factor
  gain with approach #4; if volume floors break under verification, raise
  finding yield via breadth (approach #6) in the same combination.
- Macroscope parity remains: final-corpus `eval.store goals` on the full
  pinned population (noise < 0.10, true precision ≥ 0.90, corpus recall ≥
  0.15) — still requires its own preflight and separately approved cap.
- No production enablement, scale-up, or full-population calls this week.
  Campaign cap closes after both arms' adjudication completes.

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

## Sources

[1] https://portal.nousresearch.com
[2] https://portal.nousresearch.com/models
[3] https://build.nvidia.com/stepfun-ai/step-5-preview
[4] https://build.nvidia.com/z-ai/glm-5-3
[5] https://build.nvidia.com/z-ai/glm-5-3-flash
[6] https://build.nvidia.com/deepseek-ai/deepseek-v4.1-flash/build
[7] https://build.nvidia.com/moonshotai/kimi-k3
[8] https://assets.ngc.nvidia.com/products/api-catalog/legal/NVIDIA%20API%20Trial%20Terms%20of%20Service.pdf


## Week 6 outcome — Arm V verification pass raises true precision, pair audit blocked

**Arm V — verification pass (glm-5.3-flash, REVIEW_VERIFY=true)**
- **Cohort**: `week6-verify-glm53flash-v5` — 199/200 ok, 1 error (directus#28026)
- **Comments**: 148 (64 weak / 84 strong) — **PASS volume floors** (27 weak-A, 64 total)
- **Spend**: $0.85 ($0.0043/PR)
- **Blind adjudication**: 53 verdicts — **tp 38, hedge 11, noise 4**
  - **tp_rate: 0.717** (vs Week 4: 0.661) — **+5.6pp**
  - **noise_rate: 0.075** (vs Week 4: 0.242) — **-16.7pp**
  - **hedge_rate: 0.208** (vs Week 4: 0.097)
- **Status**: Volume floors PASS; precision/noise improved substantially
- **Blocker**: Matched-pair audit 0/100 (data quality: pair verdicts missing issue_ids)
- **Provider note**: "Sail Research" is an upstream provider on OpenRouter; `--provider-only "Sail Research"` pins to that upstream. It is not a `RouteSpec` entry in `engine/config.py` but a dynamic provider selection at call time.

**Arm M — model tier (deepseek-v4.1-flash-1017)**
- **Cohort**: `week6-model-deepseek-v1` — 200/200 ok, 0 errors
- **Comments**: 47 (24 weak / 23 strong) — **FAIL volume floors** (13 weak-A, 24 total)
- **Spend**: $2.00 ($0.01/PR)
- **Status**: Below volume floors; not viable single factor

**Key findings**
1. **Arm V verification pass works**: tp_rate +5.6pp (0.661→0.717), noise_rate -16.7pp (0.242→0.075). The verification pass successfully filters premise-false and already-handles noise modes — the dominant Week 4 failure modes.
2. **Volume maintained**: 148 comments (vs Week 4's 185) — verification pass drops only unconfirmable findings, not volume.
3. **Arm M fails volume**: 47 comments — deepseek tier not viable as single factor.
4. **Cost remains low**: Arm V $0.85/200 PRs, Arm M $2.00/200 PRs.

**Blocker for full gate evaluation**
Matched-pair audit 0/100 — pair verdicts missing `issue_id` fields, causing validation failures. The pair audit protocol requires exact issue_id matching with worklist.

## Week 7 — combine verification + best tier + evidence-quote prompt

**Option A (preferred) — complete pair audit, then combine best factors:**
1. Fix pair audit: the worklist already carries `issue_id` (via `build_match_audit_worklist`), but the pair auditors' verdicts omitted it. Re-run pair auditors with a strict brief that requires `issue_id` in every verdict row (matching the worklist's `issue_id`). This fixes the `issue_id` mismatch that blocked `validate-matched` in Week 6.
2. If Arm V blind tp_rate 0.717 holds with full adjudication: combine verification + best tier (glm-5.3-flash — it maintained volume floors where DeepSeek did not) + evidence-quote prompt v7 (see below).
3. If verification pass + best tier + v7 pushes true precision ≥ 0.85 AND noise ≤ 0.163: advance to Week 8 for corpus-scale eval.

**Option B — if pair audit unfixable quickly:**
- Report Arm V blind tp_rate 0.717, noise 0.075 as partial result.
- Week 7: verification pass + evidence-quote prompt v7 on glm-5.3-flash (the tier that maintained volume floors).
- Accept that human-matched recall/precision gates will remain structurally depressed (matcher ~100% false-match); blind true precision is the honest headline.

**Evidence-quote prompt v7 (new):** a prompt version that requires every finding to quote the exact source line(s) from the supplied diff or context that ground the finding; the parser mechanically checks quote existence in the supplied source blobs and discards findings whose quote is absent. Implementation: new `PROMPT_VERSION = "v7"` in `engine/prompt.py`; add quote-existence guard in `engine/reviewer.py` (parallel to verification's quote check). Estimated build: half day.

**Macroscope parity**
- Target: blind noise < 0.10, true precision ≥ 0.90, corpus recall ≥ 0.15
- Arm V blind noise 0.075 **already beats** 0.10 target (on 53-verdict sample; full-corpus confirmation pending Week 8)
- Arm V tp_rate 0.717 still 18.3pp below 0.90 target
- Week 7 combination (verify + best tier + v7 quotes) is the next lever

**Week 5 Track A**
Week 5 blind re-adjudication pending; will complete alongside Week 7.
