# Product Build: Pascal v0 → deployable GitHub-integrated service

## Current state (v0, committed on master)
The **delivery layer already exists and is complete**:
- `delivery/github.py` — GitHub App (JWT, install tokens, PR fetch, list files/reviews, create review)
- `delivery/server.py` — HTTP webhook ingress (loopback default, TLS upstream), `/healthz`, `/github/webhook`
- `delivery/webhook.py` — signed webhook intake (HMAC verify before parse, durable queue)
- `delivery/worker.py` — dry-run queue worker (budget-capped review, run_once + loop)
- `delivery/store.py` — SQLite queue/lease + spend/result ledgers
- 5 delivery test modules

The **engine** (weeks 26–28) is fixed: matcher candidate_files, gate
category_thresholds, breadth prompt, anchor recovery.

## Product gaps (what "build out the rest" means)

| Gap | Current | Target |
|-----|---------|--------|
| **Local models** (`http://localhost:8765/v1`) | Route commented out in `engine/config.py` ROUTES | Enable a configurable local route (LOCAL_API_KEY-gated) |
| **Cloud deploy** | No Dockerfile / Procfile / entrypoint | One-command deploy: webhook server + worker, healthz, env-driven |
| **`.env.example`** | Model routing vars only | Add delivery vars (GitHub App, webhook secret, budget, DB path, local-model key) |
| **GitHub integration** | Exists (`delivery/`) | Wire into a top-level run command; document app setup |

## Principles (respect the repo's invariants)
- **Local model is opt-in**: a route is only used when its key env var is set
  (existing invariant: "a route whose key is absent is skipped, never
  fallback-invented"). Enabling local must NOT make it primary unless
  the user configures it.
- **Webhook stays loopback by default**; TLS belongs upstream (existing
  invariant in `delivery/server.py`). Cloud deploy adds a reverse-proxy
  note, not TLS in-app.
- **No new dependency** for deploy: `http.server` + the existing worker loop
  already cover it. A Docker image just packages what exists.
- **Dry-run by default**: worker `dry_run=True` stays the default; live
  posting is an explicit opt-in (existing invariant).

## Plan

### Phase 1 — Local model route (smallest complete)
- [ ] Add a `local` RouteSpec to `engine/config.py` ROUTES, gated by
      `LOCAL_API_KEY` (off by default — no key = skipped).
- [ ] Test: with `LOCAL_API_KEY` unset, the route is skipped; with it
      set and `REVIEW_BASE_URL=http://localhost:8765/v1`, it's selected.

### Phase 2 — Cloud deploy (smallest complete)
- [ ] `Dockerfile` — python:3.12-slim, copy repo, `pip install -r
      requirements.txt`, entrypoint runs webhook server + worker.
- [ ] `entrypoint.sh` — start webhook server (background) + worker loop
      (foreground), trap TERM.
- [ ] `Procfile` (or `docker-compose.yml`) — web + worker processes.
- [ ] `/healthz` already exists in `delivery/server.py` — verify it reports
      the worker alive (health handshake).

### Phase 3 — `.env.example` delivery vars
- [ ] Add: `GITHUB_APP_ID`, `GITHUB_APP_PRIVATE_KEY_PATH`,
      `GITHUB_WEBHOOK_SECRET`, `GITHUB_WEBHOOK_HOST/PORT`,
      `REVIEW_MAX_REVIEW_COST_USD`, `REVIEW_MAX_COMPLETION_TOKENS`,
      `REVIEW_DELIVERY_DB`, `LOCAL_API_KEY`, `REVIEW_MODEL`.

### Phase 4 — Top-level CLI entrypoint
- [ ] `python -m pascal` (or `main.py`) dispatching to
      `delivery.server.main` and `delivery.worker.main` so deploy runs one
      command.

### Phase 5 — Tests + docs
- [ ] Test: local route gating, Dockerfile healthz, entrypoint starts both
      processes, `.env.example` vars map to code.
- [ ] README: app setup (create GitHub App, set webhook, env), local-model
      mode, cloud deploy.

## /review gates
- No secret committed. `.env` stays gitignored.
- Local route is never primary unless configured.
- Webhook signature verified before parse (existing invariant preserved).
- All existing tests pass; new ones cover the added surface.

## Out of scope (defer)
- Live posting (stays `dry_run=True` default — a security decision)
- TLS in-app (belongs upstream at a reverse proxy)
- Multi-repo fleet management, retry/backoff tuning, dashboard