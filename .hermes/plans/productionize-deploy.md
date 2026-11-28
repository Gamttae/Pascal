# Next step: productionize the deploy path (PR #1 is code-complete and reviewed)

## What exists now (merged-into-PR #1)
- Local-model route enabled (local, `LOCAL_API_KEY`-gated).
- Containerized delivery: `Dockerfile` + `delivery/entrypoint.sh` run webhook
  server (background) + worker (foreground) in one container; SQLite ledger.
- `.env.example` documents the full env surface (model keys, local route,
  GitHub App, webhook binding, worker budget/token caps).
- `/review` closed: 3 rounds, both round-2 findings fixed and re-verified,
  zero findings.

## The gap
No test proves the deploy path actually boots. Docker is not installed here,
so `docker build` is unverified, and nothing exercises the entrypoint's
server→worker startup / healthz gate.

## Smallest complete proof (do this next)
1. **Dockerless boot check** — start `python -m delivery.server` with a test
   secret on a free port, `curl /healthz`, SIGTERM it; start
   `python -m delivery.worker --once` with dummy GitHub App vars and confirm
   it exits cleanly on an empty queue. This pins the two processes the
   entrypoint wires.
2. **Entrypoint integration test** — run `delivery/entrypoint.sh` with
   `GITHUB_WEBHOOK_SECRET` + dummy worker vars set, assert `/healthz` returns
   200 within the readiness window unre, then SIGTERM the shell and assert
   the server child stops (no orphan). Skipped if docker absent; keep as an
   `@pytest.mark.integration` gate.
3. **Dockerfile build smoke** — `docker build` + `docker run` healthcheck, on
   a host with Docker. Records the image builds and HEALTHCHECK passes.

## Env topology (already documented, applies to deploy)
- Local model (`localhost:8080/v1`) is container-local; in Docker point the
  engine at the host/sidecar model via `REVIEW_BASE_URL`, not the localhost
  route.
- Webhook binds `127.0.0.1:8765` by default; expose `0.0.0.0` only behind a
  TLS-terminating reverse proxy (existing invariant — TLS stays upstream).

## Out of scope until a live GitHub App exists
- Live review posting (`dry_run=True` is the worker default — a deliberate
  security hold).
- A real end-to-end webhook→queue→review→post against a live PR.