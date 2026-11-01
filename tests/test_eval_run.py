"""TDD for eval.run: end-to-end with a stubbed model and fixture data."""
import json

import pytest

from eval import run as run_mod


def _write_prs(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "prs.jsonl").write_text(
        "\n".join(
            json.dumps(r)
            for r in [
                {
                    "number": 39,
                    "title": "t",
                    "body": "",
                    "files": [
                        {"path": "static_layout.py", "patch": "@@ -9 +10 @@\n+new"}
                    ],
                    "line_comments": [],
                },
                {
                    "number": 44,
                    "title": "summary",
                    "body": (
                        "## Severity-critical (data loss)\n\n"
                        "**PR#39 D1 — migration could overwrite live artifacts.** "
                        "`migrate_flat_files` resolved duplicate basenames by mtime.\n"
                    ),
                    "files": [],
                    "line_comments": [],
                },
            ]
        )
        + "\n"
    )


def test_run_writes_report_and_log(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NVIDIA_API_KEY", "test-only-key")
    monkeypatch.setenv("REVIEW_PROMPT_VERSION", "v6")
    _write_prs(tmp_path)
    payload = json.dumps(
        [
            {
                "path": "static_layout.py",
                "line": 10,
                "severity": "blocker",
                "category": "data-loss",
                "title": "migration could overwrite live artifacts",
                "body": "migrate_flat_files resolves duplicate basenames by mtime",
                "confidence": 0.95,
            },
            {
                "path": "static_layout.py",
                "line": 9,
                "severity": "major",
                "category": "correctness",
                "title": "unpostable context line",
                "body": "This anchors to context, not an added line.",
                "confidence": 0.99,
            },
        ]
    )

    import engine.reviewer as reviewer
    monkeypatch.setattr(reviewer, "chat", lambda *a, **k: payload)
    import ingest.pull_requests as ing
    monkeypatch.setattr(ing, "_run_gh", lambda args: (
        "diff --git a/static_layout.py b/static_layout.py\n@@ -1 +1 @@\n+x\n"))

    rc = run_mod.main(["--benchmark-prs", "39", "--summary-pr", "44",
                       "--change", "test fixture"])
    assert rc == 0
    reports = list((tmp_path / "reports").glob("eval-*.md"))
    assert len(reports) == 1
    assert "migration could overwrite live artifacts" in reports[0].read_text()
    assert "unpostable context line" not in reports[0].read_text()
    log = (tmp_path / "reports" / "iteration-log.md").read_text()
    assert "| test fixture |" in log
    out = capsys.readouterr().out
    assert "PASS" in out and "critical recall: 1/1" in out


def test_missing_data_file_aborts(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit, match="ingest"):
        run_mod.main(["--benchmark-prs", "39", "--summary-pr", "44"])
