"""TDD for eval.ground_truth: summary body parsing, hunk parsing, candidates."""
from eval.ground_truth import (
    attach_candidate_files, inline_comment_issues,
    parse_summary_body, summary_diff_hunks
)

SUMMARY_BODY = """Addresses the reviewer findings from the post-merge `/review`.

## Severity-critical (data loss)

**PR#40 D1 — non-streaming fallback report discarded after a stalled stream.** `_stream_hollow` declared any run with events non-empty hollow, then finalized with only the streamed aggregate.

**PR#39 D1 — migration could overwrite live artifacts.** `migrate_flat_files` resolved duplicate basenames by mtime.

## Medium

**PR#41 D2/D3** — AGENTS.md builder count corrected to four; `sse_heartbeat_ms` becomes real config.
"""


def test_parse_summary_body() -> None:
    issues = parse_summary_body(SUMMARY_BODY)
    assert [(i.pr, i.id, i.severity) for i in issues] == [
        (40, "D1", "critical"), (39, "D1", "critical"), (41, "D2/D3", "medium")]
    assert "stalled stream" in issues[0].title
    assert "_stream_hollow" in issues[0].description


def test_summary_diff_hunks() -> None:
    diff = ("diff --git a/web/routes/streaming_service.py b/web/routes/streaming_service.py\n"
            "@@ -300,6 +310,9 @@ def f(): context\n"
            "diff --git a/config.py b/config.py\n"
            "@@ -10 +12 @@\n-x\n")
    hunks = summary_diff_hunks(diff)
    assert hunks["web/routes/streaming_service.py"] == set(range(310, 319))
    assert hunks["config.py"] == {12}


def test_attach_candidate_files_intersects() -> None:
    from eval.ground_truth import GroundTruthIssue

    issues = parse_summary_body(SUMMARY_BODY)
    prs = {40: {"files": [{"path": "web/routes/streaming_service.py", "patch": ""},
                          {"path": "other.py", "patch": ""}]},
           39: {"files": [{"path": "static_layout.py", "patch": ""}]}}
    diff = ("diff --git a/web/routes/streaming_service.py b/web/routes/streaming_service.py\n"
            "@@ -1 +1 @@\n+x\n"
            "diff --git a/config.py b/config.py\n"
            "@@ -1 +1 @@\n+x\n")
    attach_candidate_files(issues, diff, prs)
    by_key = {(i.pr, i.id): i.candidate_files for i in issues}
    assert by_key[(40, "D1")] == {"web/routes/streaming_service.py"}
    assert by_key[(39, "D1")] == set()          # static_layout not in summary diff
    assert by_key[(41, "D2/D3")] == set()


def test_inline_comment_issues() -> None:
    prs = {39: {"line_comments": [
        {"path": "orchestrator/runner.py", "line": 12,
         "body": "P2 Badge Preserve report archives from stream cleanup"},
        {"path": "orchestrator/runner.py", "line": 20, "body": "Done"}],
        "files": [{"path": "orchestrator/runner.py", "patch": "@@ -1 +1 @@\n+x"}]}}
    summary_diff = "diff --git a/orchestrator/runner.py b/orchestrator/runner.py\n@@ -1 +1 @@\n+x"
    issues = inline_comment_issues(prs, summary_diff)
    assert len(issues) == 1                    # "Done" too short to count
    assert issues[0].severity == "inline"
    assert issues[0].candidate_files == {"orchestrator/runner.py"}