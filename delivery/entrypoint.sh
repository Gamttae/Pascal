#!/bin/sh
# Entrypoint: run the webhook server and the delivery worker in one container.
# Both run as background children so this shell stays PID 1 and forwards
# SIGTERM/SIGINT to each on shutdown. (An `exec` of the worker would reset the
# trap on exec and orphan the server child.) Both share REVIEW_DELIVERY_DB.
set -e

.venv/bin/python -m delivery.server &
SERVER_PID=$!

# Wait for the server to be ready before starting the worker.
i=0
while ! curl -fsS http://127.0.0.1:${GITHUB_WEBHOOK_PORT:-8765}/healthz >/dev/null 2>&1; do
    i=$((i + 1))
    if [ "$i" -ge 30 ]; then
        echo "webhook server did not become healthy; exiting" >&2
        kill "$SERVER_PID" 2>/dev/null || true
        exit 1
    fi
    sleep 1
done

.venv/bin/python -m delivery.worker &
WORKER_PID=$!

trap 'echo "stopping..."; kill "$SERVER_PID" "$WORKER_PID" 2>/dev/null || true' TERM INT

# Hold foreground; reap both children. wait returns the last's exit code.
wait "$WORKER_PID"
W_RC=$?
kill "$SERVER_PID" 2>/dev/null || true
wait "$SERVER_PID" 2>/dev/null || true
exit "$W_RC"