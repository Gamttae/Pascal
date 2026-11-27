"""End-to-end entrypoint boot test: delivery/entrypoint.sh.

Spins the real shell wrapper in a subprocess (server background + worker
foreground), asserts /healthz comes up, then SIGTERMs the shell and confirms
the server child is reaped (no orphan). This is the contract a Docker deploy
relies on, verified without a Docker host.
"""

import http.client
import os
import signal
import subprocess
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
ENTRYPOINT = REPO_ROOT / "delivery" / "entrypoint.sh"
PORT = 8123


@pytest.fixture()
def _boot_env(tmp_path, monkeypatch):
    """Point the subprocess at a scratch ledger + a test webhook secret."""
    env = dict(os.environ)
    env.update(
        {
            "GITHUB_WEBHOOK_SECRET": "boot-test-secret",
            "GITHUB_WEBHOOK_HOST": "127.0.0.1",
            "GITHUB_WEBHOOK_PORT": str(PORT),
            "REVIEW_DELIVERY_DB": str(tmp_path / "delivery.sqlite3"),
            # worker vars (entrypoint's foreground process reads these)
            "GITHUB_APP_ID": "1",
            "GITHUB_APP_PRIVATE_KEY_PATH": str(tmp_path / "nonexistent.pem"),
            "REVIEW_MAX_REVIEW_COST_USD": "1.0",
            "REVIEW_MAX_COMPLETION_TOKENS": "1000",
            # keep PYTHONPATH to the repo so `-m delivery.*` resolves
            "PYTHONPATH": str(REPO_ROOT) + os.pathsep + env.get("PYTHONPATH", ""),
        }
    )
    return env


def _wait_healthz(timeout_s: float = 30.0) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=2)
            conn.request("GET", "/healthz")
            resp = conn.getresponse()
            ok = resp.status == 200
            conn.close()
            if ok:
                return True
        except (ConnectionRefusedError, OSError):
            pass
        time.sleep(0.5)
    return False


def test_entrypoint_boots_and_reaps_server(_boot_env):
    proc = subprocess.Popen(
        ["sh", str(ENTRYPOINT)],
        cwd=REPO_ROOT,
        env=_boot_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert _wait_healthz(), "webhook server did not become healthy"
        # entrypoint holds worker in foreground; SIGTERM should stop both
        proc.send_signal(signal.SIGTERM)
        rc = proc.wait(timeout=15)
        assert rc == 0
        # the server child must be reaped, not orphaned
        time.sleep(1.0)
        assert not _wait_healthz(timeout_s=2.0), "server child survived SIGTERM (orphan)"
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)