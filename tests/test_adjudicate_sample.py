"""Sampling output carries the same exact identity used by adjudication."""

import importlib.util
import json
import sys
from pathlib import Path

from eval.comment_match import record_fingerprint

REPO = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "adjudicate_sample", REPO / "scripts" / "adjudicate_sample.py"
)
assert _spec is not None and _spec.loader is not None
sample = importlib.util.module_from_spec(_spec)
sys.modules["adjudicate_sample"] = sample
_spec.loader.exec_module(sample)


def test_sample_prints_record_fingerprint_and_original_comment_index(
    tmp_path, monkeypatch, capsys
):
    matched = {
        "path": "a.py",
        "line": 1,
        "severity": "major",
        "category": "correctness",
        "title": "matched",
        "body": "known",
        "confidence": 0.8,
    }
    unmatched = {**matched, "line": 2, "title": "sampled", "body": "check this"}
    record = {
        "repo": "o/r",
        "number": 1,
        "status": "ok",
        "engine_comments": [matched, unmatched],
        "matched": [{"comment": matched, "issue_id": "g1"}],
    }
    results = tmp_path / "results.jsonl"
    results.write_text(json.dumps(record) + "\n")
    monkeypatch.setattr(
        sys, "argv", ["adjudicate_sample.py", "1", "42", "--results", str(results)]
    )

    assert sample.main() == 0
    output = capsys.readouterr().out

    assert f"record_fingerprint={record_fingerprint(record)}" in output
    assert "comment_index=1" in output
    assert "title: sampled" in output
