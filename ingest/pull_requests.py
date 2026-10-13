"""Fetch PRs (diffs + review data) from GitHub via the `gh` CLI.

Uses the user's existing gh authentication — no tokens in code, no SDK dep.
Writes one JSON record per PR to data/prs.jsonl.

    python -m ingest.pull_requests --repo alexyaoyang/Olympus \
        --prs 39,40,41,44 --out data/prs.jsonl
"""
from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

# Generated/irrelevant paths: not worth review tokens.
SKIP_PREFIXES = ("static/", ".venv/", "__pycache__/", "node_modules/")
SKIP_FILES = {"package-lock.json", "yarn.lock", "poetry.lock"}
MAX_PATCH_LINES = 400


def _run_gh(args: list[str]) -> str:
    proc = subprocess.run(["gh", *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout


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


def _parse_jsonl(text: str) -> list[dict]:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def fetch_pr(repo: str, number: int) -> dict:
    meta = json.loads(_run_gh([
        "pr", "view", str(number), "--repo", repo,
        "--json", "number,title,body,reviews",
    ]))
    # `gh pr view --json files` does NOT include per-file patches (only
    # path/additions/deletions), so patches come from the REST files
    # endpoint, paginated and streamed as JSONL via `--jq '.[]'`.
    raw_files = _run_gh([
        "api", f"repos/{repo}/pulls/{number}/files", "--paginate", "--jq", ".[]",
    ])
    files = _parse_jsonl(raw_files)
    line_comments = json.loads(_run_gh([
        "api", f"repos/{repo}/pulls/{number}/comments",
    ]))
    return {
        "number": meta["number"],
        "title": meta["title"],
        "body": meta.get("body") or "",
        "files": _clean_files(files),
        "line_comments": [
            {"path": c.get("path", ""), "line": c.get("line") or 0,
             "user": (c.get("user") or {}).get("login", ""),
             "body": c.get("body") or ""}
            for c in line_comments
        ],
        "reviews": [
            {"state": r.get("state", ""),
             "user": (r.get("author") or {}).get("login", ""),
             "body": r.get("body") or ""}
            for r in (meta.get("reviews") or [])
        ],
    }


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
