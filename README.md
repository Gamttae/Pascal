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

## Layout

- `engine/` — prompt → model → precision gate → comments
- `ingest/` — gh CLI → data/prs.jsonl
- `eval/` — ground truth (PR #44), matching, metrics, the bar
