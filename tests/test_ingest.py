"""TDD for ingest.pull_requests: gh wrapper, cleaning rules, JSONL shape."""
import base64
import json

import pytest

from ingest import pull_requests


@pytest.fixture
def fake_gh(monkeypatch):
    calls = []

    def _run(args):
        calls.append(args)
        if args[0] == "pr":
            return json.dumps(
                {
                    "number": 39,
                    "title": "T",
                    "body": "B",
                    "headRefOid": "head-39",
                    "baseRefOid": "base-39",
                    "reviews": [
                        {
                            "state": "APPROVED",
                            "author": {"login": "bob"},
                            "body": "LGTM, ship it whenever you are ready",
                        }
                    ],
                }
            )
        if args[1].endswith("/files"):
            # REST files endpoint: JSONL stream of file objects
            return "\n".join(json.dumps(f) for f in [
                {"filename": "orchestrator/runner.py", "patch": "@@ -1 +1 @@\n+a"},
                {"filename": "static/chart_1.png", "patch": None},
                {"filename": "package-lock.json", "patch": "+{}"},
                {"filename": "big.py", "patch": "\n".join(["+x"] * 500)},
            ])
        if args[1].endswith("/comments"):
            return "\n".join(
                json.dumps(c)
                for c in [
                    {
                        "path": "orchestrator/runner.py",
                        "line": 12,
                        "user": {"login": "alice"},
                        "body": "P2 finding",
                    },
                ]
            )
        return "[]"

    monkeypatch.setattr(pull_requests.subprocess, "run",
                        lambda cmd, **kw: type("P", (), {
                            "returncode": 0, "stdout": _run(cmd[1:]), "stderr": ""})())
    return calls


def test_fetch_pr_shape(fake_gh):
    rec = pull_requests.fetch_pr("owner/repo", 39)
    assert rec["number"] == 39 and rec["title"] == "T" and rec["body"] == "B"
    assert rec["line_comments"] == [{"path": "orchestrator/runner.py",
                                     "line": 12, "user": "alice",
                                     "body": "P2 finding"}]
    assert rec["reviews"] == [{"state": "APPROVED", "user": "bob",
                               "body": "LGTM, ship it whenever you are ready"}]
    assert (rec["base_sha"], rec["head_sha"]) == ("base-39", "head-39")
    assert [f["path"] for f in rec["files"]] == ["orchestrator/runner.py", "big.py"]


def test_fetch_pr_recovers_the_anchor_from_original_line(monkeypatch):
    """GitHub nulls ``line`` on a comment made against a since-moved commit;
    the real anchor survives in ``original_line`` and must not be lost.

    The old ``c.get("line") or 0`` coerced the null to 0, which then let the
    50-line matcher tolerance reach only lines 0-50 of a file — silently
    unmatchable against a finding at the comment's true line.
    """
    def _run(args):
        if args[0] == "pr":
            return json.dumps({"number": 7, "title": "T", "body": "B",
                               "headRefOid": "h", "baseRefOid": "b",
                               "reviews": []})
        if args[1].endswith("/files"):
            return json.dumps({"filename": "a.py", "patch": "@@ -1 +1 @@\n+x"})
        if args[1].endswith("/comments"):
            return "\n".join(json.dumps(c) for c in [
                # outdated comment: line null, real anchor in original_line
                {"path": "a.py", "line": None, "original_line": 235,
                 "user": {"login": "alice"}, "body": "P2 finding here"},
                # live comment: line present, original_line also present
                {"path": "a.py", "line": 12, "original_line": 12,
                 "user": {"login": "bob"}, "body": "another finding"},
                # no line on either field stays genuinely unanchored
                {"path": "a.py", "line": None, "original_line": None,
                 "user": {"login": "carol"}, "body": "third finding"},
            ])
        return "[]"

    monkeypatch.setattr(pull_requests.subprocess, "run",
                        lambda cmd, **kw: type("P", (), {
                            "returncode": 0, "stdout": _run(cmd[1:]),
                            "stderr": ""})())

    rec = pull_requests.fetch_pr("owner/repo", 7)
    assert rec["line_comments"][0]["line"] == 235   # recovered, not 0
    assert rec["line_comments"][1]["line"] == 12    # live line wins
    assert rec["line_comments"][2]["line"] is None  # no false line-0 anchor



def test_fetch_pr_refs_only_requests_current_base_and_head_shas(monkeypatch):
    calls = []

    def run_gh(args):
        calls.append(args)
        return json.dumps({"baseRefOid": "a" * 40, "headRefOid": "b" * 40})

    monkeypatch.setattr(pull_requests, "_run_gh_guarded", run_gh)

    assert pull_requests.fetch_pr_refs("owner/repo", 39) == ("a" * 40, "b" * 40)
    assert calls == [[
        "pr", "view", "39", "--repo", "owner/repo", "--json", "headRefOid,baseRefOid"
    ]]


def test_fetch_pr_paginates_review_comments(monkeypatch):
    comments = [
        {
            "path": f"src/{i}.py",
            "line": i + 1,
            "user": {"login": "alice"},
            "body": f"comment {i}",
        }
        for i in range(101)
    ]
    calls = []

    def run_gh(args):
        calls.append(args)
        if args[:2] == ["pr", "view"]:
            return json.dumps(
                {
                    "number": 7,
                    "title": "T",
                    "body": "",
                    "headRefOid": "head-sha",
                    "baseRefOid": "base-sha",
                    "reviews": [],
                }
            )
        if args[0] == "api" and "/files" in args[1]:
            return ""
        if args[0] == "api" and "/comments" in args[1]:
            return "\n".join(json.dumps(comment) for comment in comments)
        return "[]"

    monkeypatch.setattr(pull_requests, "_respect_rate_limit", lambda: None)
    monkeypatch.setattr(pull_requests, "_run_gh", run_gh)

    pr = pull_requests.fetch_pr("owner/repo", 7)

    comment_call = next(
        args for args in calls if args[0] == "api" and "/comments" in args[1]
    )
    assert "--paginate" in comment_call
    assert comment_call[-2:] == ["--jq", ".[]"]
    assert len(pr["line_comments"]) == 101


def test_fetch_pr_retrieves_bounded_head_context(monkeypatch):
    source = "\n".join(f"line {i}" for i in range(1, 201))
    calls = []

    def run_gh(args):
        calls.append(args)
        if args[:2] == ["pr", "view"]:
            return json.dumps(
                {
                    "number": 7,
                    "title": "T",
                    "body": "",
                    "headRefOid": "head-sha",
                    "baseRefOid": "base-sha",
                    "reviews": [],
                }
            )
        if args[0] == "api" and "/files" in args[1]:
            return json.dumps(
                {"filename": "src/target.py", "patch": "@@ -8,2 +8,2 @@\n-old\n+new"}
            )
        if args[0] == "api" and "/contents/" in args[1]:
            encoded = base64.b64encode(source.encode()).decode()
            return "\n".join(encoded[i : i + 60] for i in range(0, len(encoded), 60))
        return ""

    monkeypatch.setattr(pull_requests, "_respect_rate_limit", lambda: None)
    monkeypatch.setattr(pull_requests, "_run_gh", run_gh)
    pr = pull_requests.fetch_pr("owner/repo", 7, include_context=True)

    file = pr["files"][0]
    assert pr["head_sha"] == "head-sha"
    assert pr["base_sha"] == "base-sha"
    assert pr["repo_context_requested"] == 1
    assert pr["repo_context_retrieved"] == 1
    assert pr["repo_context_outcomes"] == [
        {"path": "src/target.py", "status": "retrieved"}
    ]
    assert "8| line 8" in file["context"]
    assert "28| line 28" in file["context"]
    assert "200| line 200" not in file["context"]
    assert any(
        "contents/src/target.py?ref=head-sha" in a for call in calls for a in call
    )


def test_fetch_pr_reports_context_miss_without_head_sha(monkeypatch):
    calls = []

    def run_gh(args):
        calls.append(args)
        if args[:2] == ["pr", "view"]:
            return json.dumps({"number": 7, "title": "T", "reviews": []})
        if args[0] == "api" and "/files" in args[1]:
            return json.dumps(
                {"filename": "src/target.py", "patch": "@@ -1 +1 @@\n-old\n+new"}
            )
        return ""

    monkeypatch.setattr(pull_requests, "_respect_rate_limit", lambda: None)
    monkeypatch.setattr(pull_requests, "_run_gh", run_gh)
    pr = pull_requests.fetch_pr("owner/repo", 7, include_context=True)

    assert pr["repo_context_requested"] == 1
    assert pr["repo_context_retrieved"] == 0
    assert pr["repo_context_outcomes"] == [
        {
            "path": "src/target.py",
            "status": "not_attempted",
            "reason": "missing_head_sha",
        }
    ]
    assert not any("/contents/" in a for call in calls for a in call)


def test_fetch_pr_records_per_file_context_fetch_failure(monkeypatch):
    source = "target = 1\n"

    def run_gh(args):
        if args[:2] == ["pr", "view"]:
            return json.dumps(
                {
                    "number": 7,
                    "title": "T",
                    "headRefOid": "head-sha",
                    "baseRefOid": "base-sha",
                    "reviews": [],
                }
            )
        if args[0] == "api" and "/files" in args[1]:
            return "\n".join(
                json.dumps(file)
                for file in (
                    {
                        "filename": "src/ok.py",
                        "patch": "@@ -1 +1 @@\\n-old\\n+new",
                    },
                    {
                        "filename": "src/missing.py",
                        "patch": "@@ -1 +1 @@\\n-old\\n+new",
                    },
                    {"filename": "src/no-hunks.py", "patch": "binary file changes"},
                )
            )
        if args[0] == "api" and "/contents/" in args[1]:
            if "src/missing.py" in args[1]:
                raise RuntimeError("gh api failed: Not Found (HTTP 404)")
            return base64.b64encode(source.encode()).decode()
        return ""

    monkeypatch.setattr(pull_requests, "_respect_rate_limit", lambda: None)
    monkeypatch.setattr(pull_requests, "_run_gh", run_gh)
    pr = pull_requests.fetch_pr("owner/repo", 7, include_context=True)

    assert pr["repo_context_requested"] == 3
    assert pr["repo_context_retrieved"] == 1
    assert pr["repo_context_outcomes"] == [
        {"path": "src/ok.py", "status": "retrieved"},
        {
            "path": "src/missing.py",
            "status": "not_retrieved",
            "reason": "http_404",
        },
        {
            "path": "src/no-hunks.py",
            "status": "not_retrieved",
            "reason": "no_hunks",
        },
    ]


def test_fetch_pr_refuses_a_mixed_diff_if_refs_change_mid_fetch(monkeypatch):
    metadata_calls = 0

    def run_gh(args):
        nonlocal metadata_calls
        if args[:2] == ["pr", "view"]:
            metadata_calls += 1
            head = "head-a" if metadata_calls == 1 else "head-b"
            return json.dumps(
                {
                    "number": 7,
                    "title": "T",
                    "body": "",
                    "headRefOid": head,
                    "baseRefOid": "base-a",
                    "reviews": [],
                }
            )
        if args[0] == "api" and "/files" in args[1]:
            return ""
        return ""

    monkeypatch.setattr(pull_requests, "_respect_rate_limit", lambda: None)
    monkeypatch.setattr(pull_requests, "_run_gh", run_gh)

    with pytest.raises(RuntimeError, match="refs changed during fetch"):
        pull_requests.fetch_pr("owner/repo", 7)


def test_clean_files_skips_generated_and_truncates():
    files = pull_requests._clean_files([
        {"path": "static/chart_1.png", "patch": "binary"},
        {"path": "package-lock.json", "patch": "+{}"},
        {"path": "big.py", "patch": "\n".join(["+x"] * 500)},
    ])
    assert [f["path"] for f in files] == ["big.py"]
    assert "truncated 100 more lines" in files[0]["patch"]


def test_main_writes_jsonl(tmp_path, fake_gh, capsys):
    out = tmp_path / "prs.jsonl"
    rc = pull_requests.main(["--repo", "owner/repo", "--prs", "39,40",
                             "--out", str(out)])
    assert rc == 0
    lines = out.read_text().splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0])["number"] == 39
    assert "wrote" in capsys.readouterr().out


def test_gh_failure_raises(monkeypatch):
    monkeypatch.setattr(pull_requests.subprocess, "run",
                        lambda cmd, **kw: type("P", (), {
                            "returncode": 1, "stdout": "", "stderr": "boom"})())
    with pytest.raises(RuntimeError, match="boom"):
        pull_requests.fetch_pr("owner/repo", 1)


def _patch_rate(monkeypatch, remaining, reset):
    pull_requests._rate_reset_usage()
    rate_json = json.dumps({"remaining": remaining, "reset": reset})
    pr_json = json.dumps({
        "number": 39, "title": "T", "body": "B", "reviews": []})

    def _run(cmd, **kw):
        args = cmd[1:]
        if args[:2] == ["api", "rate_limit"]:
            out = rate_json
        elif args[0] == "pr":
            out = pr_json
        elif args[1].endswith("/files"):
            out = ""
        elif args[1].endswith("/comments"):
            out = ""
        else:
            out = "[]"
        return type("P", (), {"returncode": 0, "stdout": out, "stderr": ""})()

    monkeypatch.setattr(pull_requests.subprocess, "run", _run)


def test_rate_limiter_sleeps_when_budget_low(monkeypatch):
    """A long run must not burn the hourly core cap into a 403 wave."""
    slept = []
    monkeypatch.setattr(pull_requests.time, "sleep",
                        lambda s: slept.append(s))
    reset = int(__import__("time").time()) + 3600
    _patch_rate(monkeypatch, 10, reset)

    pull_requests.fetch_pr("owner/repo", 39)
    assert slept, "expected a wait until the core budget resets"
    assert 3500 < slept[0] <= 3700


def test_rate_limiter_passes_through_when_healthy(monkeypatch):
    slept = []
    monkeypatch.setattr(pull_requests.time, "sleep",
                        lambda s: slept.append(s))
    _patch_rate(monkeypatch, 4000, 0)

    pull_requests.fetch_pr("owner/repo", 39)
    assert not slept


def test_failed_rate_probe_never_blocks(monkeypatch):
    """A broken probe must degrade to no protection, not hang the run."""
    slept = []
    monkeypatch.setattr(pull_requests.time, "sleep",
                        lambda s: slept.append(s))
    monkeypatch.setattr(pull_requests.subprocess, "run",
                        lambda cmd, **kw: type("P", (), {
                            "returncode": 1, "stdout": "", "stderr": "boom"})())

    with pytest.raises(RuntimeError):        # the real call still raises
        pull_requests.fetch_pr("owner/repo", 1)
    assert not slept
