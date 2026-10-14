# Review-Agent

Precision-first AI code review spike. Reviews merged PRs of
`alexyaoyang/Olympus` (the spx-forecaster repo) against the human reviewer
findings documented in PR #44, and iterates until the bar in
`reports/iteration-log.md` is met.

## Run

```bash
unset PYTHONPATH
.venv/bin/python -m ingest.pull_requests --repo alexyaoyang/Olympus --prs 39,40,41,44
.venv/bin/python -m eval.run --change "baseline"
```

## Model routing

The engine only calls providers from the Hermes set — `ROUTES` in
`engine/config.py` mirrors `~/.hermes/config.yaml` (main model +
`fallback_providers`, same order). Each route needs its key in the project
`.env` (`NOUS_API_KEY` / `NVIDIA_API_KEY` / `OPENROUTER_API_KEY`); a route
without a key is skipped, never invented, and a run with no keyed route fails
fast instead of billing an accidental provider. `REVIEW_MODEL` pins the
primary to any id **inside** that set (an outside id is refused); the rest of
the keyed chain stays behind it as fallback, tried in order on failure, each
answer cached under its own model. `REVIEW_BASE_URL` + `REVIEW_API_KEY` is
the explicit single-route escape hatch for one-off experiments.

OpenRouter routes are additionally pinned to the **cheapest provider**
for the model, chosen from the live catalog
(`GET /models/{id}/endpoints`, blended 50/50 prompt/completion rate,
cached 1h) via the request's `provider` field with
`allow_fallbacks: false` — OpenRouter's own default routing does not
pick the cheapest provider, and a `:floor` model slug only pins
quantization, not the provider. Candidates must be healthy (`status`
0 — the cheapest endpoint for the benchmark model is currently
disrupted) and have stated capacity that fits the prompt at a 90%
margin; ineligible candidates fall through to the next cheapest, and a
catalog with no eligible endpoint (or an unreachable catalog) leaves
the call unpinned — best-effort cost control, never a failed review.
`:free` models are never pinned — they are already zero-rated.

## Layout

- `engine/` — prompt → model → precision gate → comments
- `ingest/` — gh CLI → data/prs.jsonl
- `eval/` — ground truth (PR #44), matching, metrics, the bar
