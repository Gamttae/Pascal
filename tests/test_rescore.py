"""TDD for eval.rescore: offline re-scoring of an existing results file.

rescore must reuse eval.benchmark.score_pr — the single scoring
implementation — so ground-truth extraction, hunk sourcing, and record
shape cannot drift between a live run and a re-score.
"""
import inspect


from eval import rescore

PR = {
    "number": 42,
    "title": "fix cache",
    "body": "",
    "head_sha": "abc123",
    "base_sha": "base123",
    "files": [
        {"path": "src/a.py", "patch": "@@ -10,3 +20,4 @@ def f():\n ctx\n+added\n ctx2"}
    ],
    "line_comments": [
        {
            "path": "src/a.py",
            "line": 21,
            "user": "alice",
            "body": "This drops the lock before the map read, so two goroutines "
            "can see a torn view of the cache",
        },
    ],
    "reviews": [{"state": "APPROVED", "user": "bob", "body": "LGTM, ship it"}],
}

STORED = {
    "repo": "o/r",
    "number": 42,
    "status": "ok",
    "model": "m",
    "repo_head_sha": "abc123",
    "repo_base_sha": "base123",
    "min_confidence": 0.5,
    "reasoning": None,
    "engine_comments": [
        {
            "path": "src/a.py",
            "line": 21,
            "severity": "major",
            "category": "concurrency",
            "title": "lock dropped before read",
            "body": "the map read races the writer",
            "confidence": 0.9,
        },
    ],
}


def test_rescore_one_reuses_score_pr(tmp_path, monkeypatch):
    monkeypatch.setattr(rescore, "fetch_pr", lambda repo, number: PR)
    rec = rescore.rescore_one(STORED)
    assert rec["status"] == "ok"
    assert rec["metrics"]["matched"] == 1     # token overlap with alice's comment
    assert rec["metrics"]["precision"] == 1.0
    assert rec["engine_comments"] == STORED["engine_comments"]  # never regenerated
    assert (rec["repo_base_sha"], rec["repo_head_sha"]) == ("base123", "abc123")


def test_rescore_reclassifies_records_with_fixed_gt_filter(tmp_path, monkeypatch):
    """A record the old filter mislabeled no-ground-truth (its human
    comments were dropped by the approval-prefix bug) must come back
    scored when the fixed filter keeps them."""
    pr = dict(PR, line_comments=[], reviews=[
        {"state": "COMMENTED", "user": "alice",
         "body": "Thanks for the cleanup! One improvement: the retry loop "
                 "should close the socket before reconnecting, otherwise the "
                 "old connection leaks on every failure"}])
    monkeypatch.setattr(rescore, "fetch_pr", lambda repo, number: pr)
    rec = rescore.rescore_one(dict(STORED, status="no-ground-truth"))
    assert rec["status"] == "ok"
    assert rec["metrics"]["gt_issues"] == 1


def test_rescore_refuses_a_changed_source_head(tmp_path, monkeypatch):
    monkeypatch.setattr(
        rescore, "fetch_pr", lambda repo, number: dict(PR, head_sha="different-head")
    )

    with __import__("pytest").raises(ValueError, match="head changed"):
        rescore.rescore_one(STORED)


def test_rescore_refuses_stored_outputs_without_exact_source_refs(monkeypatch):
    calls = []
    monkeypatch.setattr(
        rescore, "fetch_pr", lambda repo, number: calls.append((repo, number))
    )

    with __import__("pytest").raises(ValueError, match="lacks repo_base_sha"):
        rescore.rescore_one(
            {
                k: v
                for k, v in STORED.items()
                if k not in ("repo_base_sha", "repo_head_sha")
            }
        )
    assert calls == []


def test_rescore_does_not_handroll_scoring():
    """Single-definition invariant: the re-score path must call
    bench.score_pr, not re-implement GT extraction or matching. Checks
    the code (imports + the rescore_one body), not the module docstring,
    which names the old modules when explaining the fix."""
    import ast
    tree = ast.parse(inspect.getsource(rescore))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
        elif isinstance(node, ast.Import):
            imported.update(a.name for a in node.names)
    assert not any(m.split(".")[-1] in ("match", "gt_review") for m in imported)
    body = inspect.getsource(rescore.rescore_one)
    assert "score_pr" in body
    assert "match_all" not in body
    assert "review_pr" not in body          # never calls the model


def test_rescore_records_errors_per_pr(tmp_path, monkeypatch):
    def boom(repo, number):
        raise RuntimeError("gh exploded")
    monkeypatch.setattr(rescore, "fetch_pr", boom)
    with __import__("pytest").raises(RuntimeError, match="gh exploded"):
        rescore.rescore_one(STORED)
