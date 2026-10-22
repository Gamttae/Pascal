import hashlib
import json

import pytest

from eval import benchmark, store
from eval.comment_match import record_fingerprint


def _write_jsonl(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return path


def _write_identity(path, keys):
    canonical = "".join(
        f"{repo}\t{number}\n" for repo, number in sorted(keys)
    )
    path.write_text(
        json.dumps(
            {
                "name": "test-corpus",
                "key_count": len(keys),
                "keyset_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
            },
            sort_keys=True,
        )
        + "\n"
    )
    return path


def _scored_record(repo="o/r", number=1):
    comment = {
        "path": "a.py",
        "line": 10,
        "severity": "major",
        "category": "correctness",
        "title": "confirmed finding",
        "body": "verified",
        "confidence": 0.9,
    }
    return {
        "repo": repo,
        "number": number,
        "repo_base_sha": "b" * 40,
        "repo_head_sha": "c" * 40,
        "status": "ok",
        "model": "test-model",
        "min_confidence": 0.5,
        "reasoning": "medium",
        "title": "fixture",
        "engine_comments": [comment],
        "matched": [{"comment": comment, "issue_id": "g0"}],
        "gt_issues": [
            {
                "id": "g0",
                "kind": "line",
                "severity": "major",
                "title": "ground truth",
                "description": "fixture issue",
                "files": ["a.py"],
                "matched": True,
            }
        ],
        "metrics": {
            "engine_comments": 1,
            "matched": 1,
            "nits": 0,
            "gt_issues": 1,
            "matched_gt": 1,
            "precision": 1.0,
            "recall": 1.0,
        },
    }


def _ingest_one_perfect_record(tmp_path):
    record = _scored_record()
    db = tmp_path / "scores.sqlite3"
    results = _write_jsonl(tmp_path / "results.jsonl", [record])
    store.ingest(results, "v1", db)
    pair = {
        "repo": record["repo"],
        "number": record["number"],
        "record_fingerprint": record_fingerprint(record),
        "comment_index": 0,
        "issue_id": "g0",
        "repo_base_sha": record["repo_base_sha"],
        "repo_head_sha": record["repo_head_sha"],
        "verdict": "same",
        "evidence": "The exact issues match at the pinned source.",
    }
    pair_path = _write_jsonl(tmp_path / "pairs.jsonl", [pair])
    store.ingest_match_adjudications(pair_path, "v1", db)
    manifest = _write_jsonl(
        tmp_path / "one-key-pinned.jsonl",
        [
            {
                "repo": record["repo"],
                "number": record["number"],
                "base_sha": record["repo_base_sha"],
                "head_sha": record["repo_head_sha"],
            }
        ],
    )
    return record, db, manifest


def test_full_goal_report_rejects_subset_against_approved_corpus_identity(tmp_path):
    record, db, one_key_manifest = _ingest_one_perfect_record(tmp_path)
    full_identity = _write_identity(
        tmp_path / "full-identity.json", [("o/r", 1), ("o/r", 2)]
    )
    single_identity = _write_identity(tmp_path / "single-identity.json", [("o/r", 1)])

    subset_report = store.final_goals(
        db, "v1", one_key_manifest, corpus_identity_path=full_identity
    )
    valid_report = store.final_goals(
        db, "v1", one_key_manifest, corpus_identity_path=single_identity
    )

    assert subset_report["status"] == "unevaluable"
    assert subset_report["manifest_identity_valid"] is False
    assert all(row["pass"] is None for row in subset_report["rows"])
    assert valid_report["status"] == "met"
    assert valid_report["manifest_identity_valid"] is True


def test_pin_manifest_rejects_subset_before_fetch(tmp_path, monkeypatch):
    manifest = _write_jsonl(
        tmp_path / "manifest.jsonl", [{"repo": "o/r", "number": 1}]
    )
    identity = _write_identity(
        tmp_path / "full-identity.json", [("o/r", 1), ("o/r", 2)]
    )
    output = tmp_path / "pinned.jsonl"
    monkeypatch.setattr(
        benchmark,
        "fetch_pr",
        lambda *args, **kwargs: pytest.fail("fetch must not start for a subset"),
    )

    with pytest.raises(ValueError, match="manifest identity does not match"):
        benchmark.pin_manifest(
            manifest,
            output,
            workers=1,
            corpus_identity_path=identity,
        )

    assert not output.exists()
