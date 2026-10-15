"""TDD for eval.benchmark: scoring, resume, error isolation."""
import json

import pytest

from eval import benchmark as bench
from engine.schema import Comment


def _c(path="src/a.py", line=10, sev="major", title="lock dropped before read",
       conf=0.9):
    return Comment(path=path, line=line, severity=sev, category="concurrency",
                   title=title, body="the map read races the writer", confidence=conf)


PR = {
    "number": 42, "title": "fix cache", "body": "",
    "files": [{"path": "src/a.py",
               "patch": "@@ -8,5 +10,5 @@ def f():\n ctx\n-old\n+new\n ctx"},
              {"path": "src/b.py",
               "patch": "@@ -3,2 +3,2 @@ def h():\n ctx\n+added"}],
    "line_comments": [
        {"path": "src/a.py", "line": 12, "user": "alice",
         "body": "This drops the lock before the map read, so two goroutines "
                 "can see a torn view of the cache"},
        {"path": "src/b.py", "line": 5, "user": "carol",
         "body": "The cleanup loop never releases the connection pool, so each "
                 "request leaks a socket until the process restarts"},
        {"path": "src/a.py", "line": 30, "user": "dependabot[bot]", "body": "bump"},
    ],
    "reviews": [{"state": "APPROVED", "user": "bob", "body": "LGTM, ship it"}],
}

SETTINGS = None  # constructed lazily via a stub


class _Settings:
    model = "test-model"
    min_confidence = 0.7
    reasoning = None


def test_process_one_scores_and_drops_bots(tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "fetch_pr", lambda repo, number: PR)
    monkeypatch.setattr(bench, "review_pr", lambda pr, settings: [_c()])
    rec = bench.process_one({"repo": "o/r", "number": 42}, _Settings())
    assert rec["status"] == "ok"
    assert rec["metrics"]["engine_comments"] == 1
    assert rec["metrics"]["matched"] == 1          # matches the alice comment
    assert rec["metrics"]["precision"] == 1.0
    assert rec["metrics"]["recall"] == 0.5         # 1 of 2 human comments
    # the dependabot comment must not be ground truth
    assert all("bump" not in i["description"] for i in rec["gt_issues"])


def test_process_one_no_ground_truth(tmp_path, monkeypatch):
    pr = dict(PR, line_comments=[], reviews=[])
    monkeypatch.setattr(bench, "fetch_pr", lambda repo, number: pr)
    monkeypatch.setattr(bench, "review_pr", lambda pr, settings: [_c()])
    rec = bench.process_one({"repo": "o/r", "number": 42}, _Settings())
    assert rec["status"] == "no-ground-truth"


def test_run_resumes_and_isolates_errors(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)  # isolate from the project .env
    for var in ("REVIEW_MODEL", "REVIEW_BASE_URL", "REVIEW_API_KEY",
                "NOUS_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("NVIDIA_API_KEY", "nv")
    manifest = tmp_path / "manifest.jsonl"
    manifest.write_text("\n".join(json.dumps(e) for e in [
        {"repo": "o/r", "number": 1}, {"repo": "o/r", "number": 2},
        {"repo": "o/r", "number": 3}]) + "\n")
    out = tmp_path / "results.jsonl"
    # PR 1 already done
    out.write_text(json.dumps({"repo": "o/r", "number": 1, "status": "ok"}) + "\n")

    def fake_fetch(repo, number):
        if number == 3:
            raise RuntimeError("gh exploded")
        return dict(PR, number=number)

    monkeypatch.setattr(bench, "fetch_pr", fake_fetch)
    monkeypatch.setattr(bench, "review_pr", lambda pr, settings: [_c()])
    rc = bench.run(str(manifest), str(out), workers=1, limit=None)
    assert rc == 0
    recs = [json.loads(l) for l in out.read_text().splitlines()]
    numbers = [r["number"] for r in recs]
    assert numbers == [1, 2, 3]                    # 1 kept, 2 scored, 3 error
    assert recs[1]["status"] == "ok"
    assert recs[2]["status"] == "error"
    assert "gh exploded" in recs[2]["error"]
    assert "1 done, 2 to do" in capsys.readouterr().out


def test_run_limit_zero_processes_nothing(tmp_path, monkeypatch, capsys):
    """--limit 0 must process nothing. `if limit:` treats 0 as falsy and
    runs the whole manifest — the footgun that once launched a real
    3,484-PR run."""
    monkeypatch.chdir(tmp_path)
    for var in ("REVIEW_MODEL", "REVIEW_BASE_URL", "REVIEW_API_KEY",
                "NOUS_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("NVIDIA_API_KEY", "nv")
    manifest = tmp_path / "manifest.jsonl"
    manifest.write_text("\n".join(json.dumps(e) for e in [
        {"repo": "o/r", "number": 1}, {"repo": "o/r", "number": 2}]) + "\n")
    out = tmp_path / "results.jsonl"
    rc = bench.run(str(manifest), str(out), workers=1, limit=0)
    assert rc == 0
    assert not out.exists() or out.read_text().strip() == ""
    assert "0 to do" in capsys.readouterr().out


def test_aggregate_prints_totals(tmp_path, capsys):
    recs = tmp_path / "results.jsonl"
    for n in (1, 2):
        rec = {"repo": "o/r", "number": n, "status": "ok",
               "engine_comments": [{"title": "lock dropped before read"}],
               "matched": [{"comment": {"title": "lock dropped before read"},
                            "issue_id": "lc0"}],
               "metrics": {"engine_comments": 1, "matched": 1, "nits": 0,
                           "gt_issues": 2, "matched_gt": 1,
                           "precision": 1.0, "recall": 0.5}}
        with recs.open("a") as fh:
            fh.write(json.dumps(rec) + "\n")
    rc = bench.aggregate(str(recs))
    out = capsys.readouterr().out
    assert rc == 0
    assert "scored PRs: 2" in out
    assert "precision (ours vs humans): 1.000" in out
    assert "recall (humans we caught):  0.500" in out
    assert "unmatched engine comments (noise OR humans-missed): 0" in out


# ── matcher proximity (regression) ────────────────────────────────────
#
# The first benchmark fed the matcher's "within LINE_TOLERANCE" rule the
# positions of the HUMAN review comments (any comment in the file), so
# any engine comment within 50 lines of any human comment matched with
# zero textual agreement. A first fix fed it real diff hunks, which are
# dense and degenerated the rule to "anywhere in a changed file"
# (precision inflated to 0.826). Proximity now means the engine comment
# sits at the same code region as THAT issue's anchor line.

PATCH = "\n".join([
    "@@ -10,3 +20,4 @@ def f():", " ctx", "+added", " ctx2",
    "@@ -290,2 +300,3 @@ def g():", " ctx", "-gone",
])


def test_proximity_match_requires_the_issue_anchor(tmp_path, monkeypatch):
    """Regression: an engine comment near a HUMAN comment's line but far
    from that issue's own anchor must NOT match on proximity alone."""
    pr = {"number": 9, "title": "t", "body": "",
          "files": [{"path": "src/a.py", "patch": PATCH}],
          "line_comments": [
              {"path": "src/a.py", "line": 100, "user": "alice",
               "body": "completely unrelated note about something else entirely "
                       "here in the middle of the file with no shared words"},
          ],
          "reviews": []}
    monkeypatch.setattr(bench, "fetch_pr", lambda repo, number: pr)
    monkeypatch.setattr(bench, "review_pr", lambda pr, settings: [_c(line=250)])
    rec = bench.process_one({"repo": "o/r", "number": 9}, _Settings())
    # the comment is far from the human comment's anchor (100) and shares
    # <3 significant tokens: no match
    assert rec["metrics"]["matched"] == 0
    assert rec["metrics"]["precision"] == 0.0


def test_proximity_matches_the_issue_anchor(tmp_path, monkeypatch):
    """The same comment 20 lines from the anchor matches (the intended
    semantics: same code region as that human comment)."""
    pr = {"number": 9, "title": "t", "body": "",
          "files": [{"path": "src/a.py", "patch": PATCH}],
          "line_comments": [
              {"path": "src/a.py", "line": 100, "user": "alice",
               "body": "completely unrelated note about something else entirely "
                       "here in the middle of the file with no shared words"},
          ],
          "reviews": []}
    monkeypatch.setattr(bench, "fetch_pr", lambda repo, number: pr)
    monkeypatch.setattr(bench, "review_pr", lambda pr, settings: [_c(line=120)])
    rec = bench.process_one({"repo": "o/r", "number": 9}, _Settings())
    assert rec["metrics"]["matched"] == 1
    assert rec["metrics"]["precision"] == 1.0
