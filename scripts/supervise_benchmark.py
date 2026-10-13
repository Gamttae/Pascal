#!/usr/bin/env python3
"""Supervise the scale benchmark: kill and relaunch on stall.

Wedge failure mode (observed in production): a provider-side queue holds
connections open while the process stays alive -- result appends stop
dead (results-file mtime frozen) while the workers park in socket reads,
and nothing in the process recovers on its own. A run once sat wedged for
3.5 hours with the log showing zero errors: the failure is invisible from
inside the process.

The benchmark is resumable (PRs already in the results file are skipped)
and cache-idempotent (an in-flight PR re-runs with its LLM response
served from data/cache), so kill-and-relaunch costs at most the in-flight
requests. This supervisor bounds any wedge to STALL_S seconds instead of
hours.

Stall = the results file has not grown for STALL_S seconds. The threshold
must exceed the longest legitimate request (measured 576.7s worst case;
the per-request timeout is 1200s) so a big in-flight request is never
killed mid-flight. A hard-killed child can leave a truncated trailing
record; trim_trailing_partial() cuts back to the last complete line
before relaunching (load_done skips unparseable lines, but the aggregate
scripts would choke on one).

Run from the repo root with a clean PYTHONPATH (the Hermes runtime leaks
its own site-packages into PYTHONPATH, which shadows the venv):

    unset PYTHONPATH
    REVIEW_REASONING=medium REVIEW_MIN_CONFIDENCE=0.5 \
    .venv/bin/python -u scripts/supervise_benchmark.py \
        --manifest data/manifest.jsonl --out data/results-final.jsonl \
        --workers 8 > data/run.log 2>&1
"""
from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

POLL_S = 30
KILL_GRACE_S = 10
MAX_RESTARTS = 60


def trim_trailing_partial(path: Path) -> None:
    """Cut a trailing partial record left by a hard-killed write.

    A complete record always ends with a newline (json.dumps + "\\n"); a
    record killed mid-write does not.
    """
    if not path.exists():
        return
    data = path.read_bytes()
    if data and not data.endswith(b"\n"):
        idx = data.rfind(b"\n")
        path.write_bytes(data[: idx + 1] if idx != -1 else b"")


def log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} supervisor: {msg}", flush=True)


def launch(manifest: str, out: str, workers: int) -> subprocess.Popen:
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    return subprocess.Popen(
        [sys.executable, "-u", "-m", "eval.benchmark",
         "--manifest", manifest, "--out", out, "--workers", str(workers)],
        env=env,
    )


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--stall-s", type=int, default=2100,
                    help="relaunch after this many seconds with no new record")
    args = ap.parse_args(argv)

    out = Path(args.out)
    restarts = 0

    while True:
        last_growth = time.time()
        child = launch(args.manifest, args.out, args.workers)
        log(f"launched pid={child.pid} (restart #{restarts}, "
            f"stall threshold {args.stall_s}s)")
        warned = False
        killed = False
        while True:
            time.sleep(POLL_S)
            rc = child.poll()
            if rc is not None:
                log(f"child exited rc={rc}")
                break
            try:
                mtime = out.stat().st_mtime
            except FileNotFoundError:
                mtime = 0.0
            if mtime > last_growth:
                last_growth = mtime
                warned = False
                continue
            stalled = time.time() - last_growth
            if stalled > args.stall_s:
                log(f"STALL: no new record for {stalled:.0f}s "
                    f"(threshold {args.stall_s}s) -- killing pid={child.pid}")
                child.send_signal(signal.SIGTERM)
                try:
                    child.wait(timeout=KILL_GRACE_S)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
                trim_trailing_partial(out)
                restarts += 1
                killed = True
                break
            if not warned and stalled > args.stall_s / 2:
                log(f"warning: no new record for {stalled:.0f}s")
                warned = True

        if not killed:
            if rc == 0:
                log("run complete (child exited 0)")
                return 0
            if restarts >= MAX_RESTARTS:
                log(f"child keeps crashing (rc={rc}) -- giving up")
                return 1
            log(f"child crashed (rc={rc}) -- relaunching in 5s")
            time.sleep(5)
        if restarts >= MAX_RESTARTS:
            log(f"too many restarts ({restarts}) -- giving up")
            return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
