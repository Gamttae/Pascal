"""TDD for ingest.pull_requests: gh wrapper, cleaning rules, JSONL shape."""
import json

import pytest

from ingest import pull_requests


@pytest.fixture
def fake_gh(monkeypatch):
    calls = []

    def _run(args):
        calls.append(args)
        if args[0] == "pr":
            return json.dumps({
                "number": 39, "title": "T", "body": "B",
                "reviews": [{"state": "APPROVED", "author": {"login": "bob"},
                             "body": "LGTM, ship it whenever you are ready"}],
            })
        if args[1].endswith("/files"):
            # REST files endpoint: JSONL stream of file objects
            return "\n".join(json.dumps(f) for f in [
                {"filename": "orchestrator/runner.py", "patch": "@@ -1 +1 @@\n+a"},
                {"filename": "static/chart_1.png", "patch": None},
                {"filename": "package-lock.json", "patch": "+{}"},
                {"filename": "big.py", "patch": "\n".join(["+x"] * 500)},
            ])
        return json.dumps([
            {"path": "orchestrator/runner.py", "line": 12,
             "user": {"login": "alice"}, "body": "P2 finding"},
        ])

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
    assert [f["path"] for f in rec["files"]] == ["orchestrator/runner.py", "big.py"]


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
