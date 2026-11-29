#!/bin/sh
# Entrypoint: run the webhook server and the delivery worker in one container.
# Both run as background children so this shell stays PID 1 and forwards
# SIGTERM/SIGINT to each on shutdown. (An `exec` of the worker would reset the
# trap on exec and orphan the server child.) Both share REVIEW_DELIVERY_DB.
set -e

# In the container the published port must reach the listener, so bind all
# interfaces by default; local direct runs keep the code's loopback default.
export GITHUB_WEBHOOK_HOST="${GITHUB_WEBHOOK_HOST:-0.0.0.0}"
# Use the interpreter the image installs into (python on PATH), not a local
# .venv that is gitignored and absent from the image.
PYTHON="${PYTHON:-python}"

"$PYTHON" -m delivery.server &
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

"$PYTHON" -m delivery.worker &
WORKER_PID=$!

trap 'echo "stopping..."; kill "$SERVER_PID" "$WORKER_PID" 2>/dev/null || true' TERM INT

# Hold foreground; reap both children. wait returns the last's exit code.
# Disable set -e here: a signaled child's nonzero wait would otherwise abort
# before the signal-to-0 mapping below runs.
set +e
wait "$WORKER_PID"
W_RC=$?
kill "$SERVER_PID" 2>/dev/null || true
wait "$SERVER_PID" 2>/dev/null || true
# A SIGTERM/SIGINT shutdown (our trap) is a clean stop; map the signal exit
# (128+15) back to 0 so orchestrators see a graceful container exit.
if [ "$W_RC" -gt 128 ] && [ $((W_RC - 128)) -le 15 ]; then
    exit 0
fi
exit "$W_RC"