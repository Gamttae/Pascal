"""Fetch PRs (diffs + review data) from GitHub via the `gh` CLI.

Uses the user's existing gh authentication — no tokens in code, no SDK dep.
Writes one JSON record per PR to data/prs.jsonl.

    python -m ingest.pull_requests --repo alexyaoyang/Olympus \
        --prs 39,40,41,44 --out data/prs.jsonl
"""
from __future__ import annotations

import argparse
import base64
import json
import logging
import re
import subprocess
import time
from pathlib import Path
from urllib.parse import quote

# Generated/irrelevant paths: not worth review tokens.
SKIP_PREFIXES = ("static/", ".venv/", "__pycache__/", "node_modules/")
SKIP_FILES = {"package-lock.json", "yarn.lock", "poetry.lock"}
MAX_PATCH_LINES = 400
SOURCE_CONTEXT_MARGIN = 20
MAX_SOURCE_CONTEXT_LINES = 120

logger = logging.getLogger(__name__)

# GitHub core API: 5000 calls/hour. A long benchmark run burns ~3 calls
# per PR; at burst rates the cap would surface mid-run as a wave of 403s
# and error records, so the guarded wrapper sleeps until the reset.
MIN_CORE_REMAINING = 100
MAX_RATE_WAIT_S = 3700.0     # the cap resets hourly; cap the wait there
RATE_PROBE_EVERY = 25        # re-read the budget every N calls

_rate = {"remaining": None, "reset": None, "calls": 0}


def _run_gh(args: list[str]) -> str:
    proc = subprocess.run(["gh", *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout


def _rate_reset_usage() -> None:
    """Clear cached rate-limit state (test isolation)."""
    _rate.update(remaining=None, reset=None, calls=0)


def _respect_rate_limit() -> None:
    """Sleep until GitHub's core budget resets when it runs low.

    Probes `gh api rate_limit` (which does not count against the cap)
    every RATE_PROBE_EVERY calls. A failed probe degrades to no
    protection — it must never block the run.
    """
    _rate["calls"] += 1
    if _rate["calls"] % RATE_PROBE_EVERY == 1 or _rate["remaining"] is None:
        try:
            data = json.loads(_run_gh(["api", "rate_limit", "--jq", ".rate"]))
            _rate["remaining"] = int(data["remaining"])
            _rate["reset"] = int(data["reset"])
        except Exception:
            return
    if _rate["remaining"] is not None and _rate["remaining"] < MIN_CORE_REMAINING:
        wait = max(0.0, float(_rate["reset"] or 0) - time.time()) + 5
        if wait > 0:
            time.sleep(min(wait, MAX_RATE_WAIT_S))
            _rate["remaining"] = None      # re-probe after waking


def _run_gh_guarded(args: list[str]) -> str:
    """_run_gh with core-budget protection (all long-run callers use this)."""
    _respect_rate_limit()
    return _run_gh(args)


def fetch_pr_diff(repo: str, number: int) -> str:
    """Raw unified diff of a PR (used for ground-truth hunk lines)."""
    return _run_gh(["pr", "diff", str(number), "--repo", repo])


def _clean_files(files: list[dict]) -> list[dict]:
    out = []
    for f in files:
        path = f.get("filename") or f.get("path", "")
        if not f.get("patch"):
            continue
        if path in SKIP_FILES or path.startswith(SKIP_PREFIXES):
            continue
        patch = f["patch"]
        lines = patch.splitlines()
        if len(lines) > MAX_PATCH_LINES:
            patch = "\n".join(lines[:MAX_PATCH_LINES]) + \
                f"\n... [truncated {len(lines) - MAX_PATCH_LINES} more lines]"
        out.append({"path": path, "patch": patch})
    return out


def _source_context(
    repo: str, head_sha: str, file: dict
) -> tuple[str | None, str | None]:
    """Fetch bounded source windows and return a safe failure reason if absent."""
    path = file["path"]
    if repo.count("/") != 1 or any(part in ("", ".", "..") for part in path.split("/")):
        return None, "invalid_path"
    hunks = []
    for match in re.finditer(
        r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", file["patch"], re.MULTILINE
    ):
        start = int(match.group(1))
        count = int(match.group(2)) if match.group(2) is not None else 1
        hunks.append(
            (
                max(1, start - SOURCE_CONTEXT_MARGIN),
                start + max(count, 1) - 1 + SOURCE_CONTEXT_MARGIN,
            )
        )
    if not hunks:
        return None, "no_hunks"

    endpoint = (
        f"repos/{quote(repo, safe='/')}/contents/"
        f"{quote(path, safe='/')}?ref={quote(head_sha, safe='')}"
    )
    try:
        encoded = _run_gh_guarded(["api", endpoint, "--jq", ".content"])
    except Exception as e:  # noqa: BLE001 — retrieval is additive, not a review blocker
        status = re.search(r"\bHTTP\s+(\d{3})\b", str(e), re.IGNORECASE)
        reason = f"http_{status.group(1)}" if status else "fetch_error"
        logger.warning(
            "source context unavailable for %s %s at %s (%s)",
            repo,
            path,
            head_sha,
            reason,
        )
        return None, reason
    try:
        source = base64.b64decode("".join(encoded.split()), validate=True).decode(
            "utf-8"
        )
    except Exception as e:  # noqa: BLE001 — malformed content is diagnostic only
        logger.warning(
            "source context invalid for %s %s at %s (%s)",
            repo,
            path,
            head_sha,
            type(e).__name__,
        )
        return None, "invalid_content"

    lines = source.splitlines()
    ranges = []
    for start, end in hunks:
        if start > len(lines):
            continue
        end = min(end, len(lines))
        if ranges and start <= ranges[-1][1] + 1:
            ranges[-1] = (ranges[-1][0], max(ranges[-1][1], end))
        else:
            ranges.append((start, end))

    selected = []
    for start, end in ranges:
        remaining = MAX_SOURCE_CONTEXT_LINES - len(selected)
        if remaining <= 0:
            break
        end = min(end, start + remaining - 1)
        selected.extend(f"{n}| {lines[n - 1]}" for n in range(start, end + 1))
    if not selected:
        return None, "empty_window"
    return "\n".join(selected), None


def _parse_jsonl(text: str) -> list[dict]:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def fetch_pr_refs(repo: str, number: int) -> tuple[str, str]:
    """Fetch only the current base/head refs for a read-only source preflight."""
    meta = json.loads(
        _run_gh_guarded(
            [
                "pr",
                "view",
                str(number),
                "--repo",
                repo,
                "--json",
                "headRefOid,baseRefOid",
            ]
        )
    )
    if not isinstance(meta, dict):
        raise ValueError("GitHub PR refs response must be a JSON object")
    return meta.get("baseRefOid") or "", meta.get("headRefOid") or ""


def fetch_pr(repo: str, number: int, *, include_context: bool = False) -> dict:
    meta = json.loads(
        _run_gh_guarded(
            [
                "pr",
                "view",
                str(number),
                "--repo",
                repo,
                "--json",
                "number,title,body,reviews,headRefOid,baseRefOid",
            ]
        )
    )
    # `gh pr view --json files` does NOT include per-file patches (only
    # path/additions/deletions), so patches come from the REST files
    # endpoint, paginated and streamed as JSONL via `--jq '.[]'`.
    raw_files = _run_gh_guarded([
        "api", f"repos/{repo}/pulls/{number}/files", "--paginate", "--jq", ".[]",
    ])
    files = _parse_jsonl(raw_files)
    files = _clean_files(files)
    head_sha = meta.get("headRefOid") or ""
    context_requested = len(files) if include_context else 0
    context_outcomes = []
    if include_context:
        for file in files:
            if not head_sha:
                context = None
                status = "not_attempted"
                reason = "missing_head_sha"
            else:
                context, reason = _source_context(repo, head_sha, file)
                status = "retrieved" if context else "not_retrieved"
            file["context"] = context
            outcome = {"path": file["path"], "status": status}
            if reason:
                outcome["reason"] = reason
            context_outcomes.append(outcome)
    raw_comments = _run_gh_guarded(
        [
            "api",
            f"repos/{repo}/pulls/{number}/comments",
            "--paginate",
            "--jq",
            ".[]",
        ]
    )
    line_comments = _parse_jsonl(raw_comments)
    latest_refs = json.loads(
        _run_gh_guarded(
            [
                "pr",
                "view",
                str(number),
                "--repo",
                repo,
                "--json",
                "headRefOid,baseRefOid",
            ]
        )
    )
    source_refs = (meta.get("baseRefOid") or "", meta.get("headRefOid") or "")
    latest_source_refs = (
        latest_refs.get("baseRefOid") or "",
        latest_refs.get("headRefOid") or "",
    )
    if latest_source_refs != source_refs:
        raise RuntimeError(f"PR {repo}#{number} base/head refs changed during fetch")
    result = {
        "number": meta["number"],
        "title": meta["title"],
        "body": meta.get("body") or "",
        "files": files,
        "head_sha": head_sha,
        "base_sha": meta.get("baseRefOid") or "",
        "repo_context_requested": context_requested,
        "repo_context_retrieved": sum(
            outcome["status"] == "retrieved" for outcome in context_outcomes
        ),
        "line_comments": [
            {
                "path": c.get("path", ""),
                # GitHub nulls ``line`` for a comment made against a commit
                # that has since moved (an "outdated" comment); the anchor
                # survives in ``original_line``. Prefer the live line, fall
                # back to the original, and only then to None — never coerce
                # a missing anchor to 0, which would silently restrict the
                # 50-line matcher tolerance to the top of the file.
                "line": c.get("line") or c.get("original_line") or None,
                "user": (c.get("user") or {}).get("login", ""),
                "body": c.get("body") or "",
            }
            for c in line_comments
        ],
        "reviews": [
            {
                "state": r.get("state", ""),
                "user": (r.get("author") or {}).get("login", ""),
                "body": r.get("body") or "",
            }
            for r in (meta.get("reviews") or [])
        ],
    }
    if include_context:
        result["repo_context_outcomes"] = context_outcomes
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", required=True, help="owner/name, e.g. alexyaoyang/Olympus")
    ap.add_argument("--prs", required=True, help="comma-separated PR numbers, e.g. 39,40,41,44")
    ap.add_argument("--out", default="data/prs.jsonl")
    args = ap.parse_args(argv)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w") as fh:
        for n in (int(x) for x in args.prs.split(",") if x.strip()):
            rec = fetch_pr(args.repo, n)
            fh.write(json.dumps(rec) + "\n")
            print(f"PR {n}: {len(rec['files'])} files, "
                  f"{len(rec['line_comments'])} line comments")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
