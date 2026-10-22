"""Tests for scripts/adjudicate_worklist.py — the adjudication producer.

The gates stay n/a until the verdict union covers the worklist exactly,
so the producer's invariants are load-bearing: a worklist that skips
an unscored weak PR converts exhaustive adjudication into a silent
partial one, and a validator that passes a short union lets a dropped
shard read as a completed protocol.
"""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "adjudicate_worklist", REPO / "scripts" / "adjudicate_worklist.py"
)
aw = importlib.util.module_from_spec(_spec)
sys.modules["adjudicate_worklist"] = aw
_spec.loader.exec_module(aw)


def _write_sets(tmp_path, prs):
    d = tmp_path / "sets"
    d.mkdir()
    (d / "weak.jsonl").write_text(
        "".join(json.dumps({"repo": r, "number": n}) + "\n" for r, n in prs)
    )
    (d / "strong.jsonl").write_text("")
    return d


def _rec(repo, number, n_comments, n_matched):
    """A results record: n_matched of its comments are matched."""
    comments = [
        {
            "path": "a.py",
            "line": i,
            "severity": "minor",
            "category": "correctness",
            "title": f"c{i}",
            "body": "b",
            "confidence": 0.8,
        }
        for i in range(n_comments)
    ]
    matched = [{"comment": comments[i], "issue_id": f"g{i}"} for i in range(n_matched)]
    gt = [
        {
            "id": f"g{i}",
            "kind": "line",
            "severity": "inline",
            "title": "h",
            "description": "d",
            "files": ["a.py"],
            "matched": i < n_matched,
        }
        for i in range(n_comments)
    ]
    return {
        "repo": repo,
        "number": number,
        "repo_base_sha": "b" * 40,
        "repo_head_sha": "c" * 40,
        "status": "ok",
        "title": "t",
        "engine_comments": comments,
        "matched": matched,
        "gt_issues": gt,
    }


def _write_results(tmp_path, recs, name="results.jsonl"):
    p = tmp_path / name
    p.write_text("".join(
        json.dumps({"repo_base_sha": "b" * 40, "repo_head_sha": "c" * 40, **r})
        + "\n"
        for r in recs
    ))
    return p


def test_build_worklist_takes_only_weak_unmatched(tmp_path):
    sets = _write_sets(tmp_path, [("o/r", 1), ("o/r", 2)])
    results = _write_results(
        tmp_path,
        [
            _rec("o/r", 1, 3, 1),  # weak: 2 unmatched
            _rec("o/r", 2, 2, 2),  # weak: all matched -> no row
            _rec("o/other", 3, 5, 0),  # not weak: ignored
        ],
    )
    rows = aw.build_worklist(results, sets)
    assert [(r["repo"], r["number"]) for r in rows] == [("o/r", 1)]
    assert [c["title"] for c in rows[0]["comments"]] == ["c1", "c2"]
    assert len(rows[0]["record_fingerprint"]) == 64
    assert [c["comment_index"] for c in rows[0]["comments"]] == [1, 2]


def test_all_records_mode_audits_full_population_and_keeps_blind_worklist_clean(tmp_path):
    sets = _write_sets(tmp_path, [("o/r", 1)])
    results = _write_results(
        tmp_path,
        [_rec("o/r", 1, 2, 1), _rec("o/other", 2, 2, 1)],
    )
    pair_worklist = aw.build_match_audit_worklist(
        results, sets, all_records=True
    )
    assert [(row["repo"], row["number"]) for row in pair_worklist] == [
        ("o/other", 2), ("o/r", 1)
    ]
    pair_verdicts = [
        {
            "repo": row["repo"],
            "number": row["number"],
            "record_fingerprint": row["record_fingerprint"],
            "comment_index": pair["comment_index"],
            "issue_id": pair["issue_id"],
            "repo_base_sha": row["repo_base_sha"],
            "repo_head_sha": row["repo_head_sha"],
            "verdict": "same",
            "evidence": "The exact pair identifies the same finding.",
        }
        for row in pair_worklist
        for pair in row["pairs"]
    ]
    audit_path = _write_results(
        tmp_path, pair_verdicts, name="all-pair-verdicts.jsonl"
    )

    blind_worklist = aw.build_worklist(
        results, sets, audit_path, all_records=True
    )

    assert [(row["repo"], row["number"]) for row in blind_worklist] == [
        ("o/other", 2), ("o/r", 1)
    ]
    assert all([comment["title"] for comment in row["comments"]] == ["c1"]
               for row in blind_worklist)
    assert all("ground_truth" not in comment for row in blind_worklist
               for comment in row["comments"])


def test_worklist_exposes_and_validates_exact_source_refs(tmp_path):
    sets = _write_sets(tmp_path, [("o/r", 1)])
    record = _rec("o/r", 1, 2, 1)
    record["repo_base_sha"] = "b" * 40
    record["repo_head_sha"] = "c" * 40
    results = _write_results(tmp_path, [record])
    worklist = aw.build_worklist(results, sets)
    row = worklist[0]
    assert row["repo_base_sha"] == record["repo_base_sha"]
    assert row["repo_head_sha"] == record["repo_head_sha"]
    comment = row["comments"][0]
    verdict = {
        "repo": row["repo"],
        "number": row["number"],
        "title": comment["title"],
        "record_fingerprint": row["record_fingerprint"],
        "comment_index": comment["comment_index"],
        "repo_base_sha": row["repo_base_sha"],
        "repo_head_sha": row["repo_head_sha"],
        "verdict": "tp",
        "evidence": "Verified at the listed head SHA.",
    }
    assert aw.validate(worklist, [verdict]) == []

    stale = {**verdict, "repo_head_sha": "d" * 40}
    assert any("head SHA" in error for error in aw.validate(worklist, [stale]))

    missing = dict(verdict)
    del missing["repo_base_sha"]
    assert any("base SHA" in error for error in aw.validate(worklist, [missing]))


def test_matched_audit_worklist_carries_exact_pair_and_source_identity(tmp_path):
    sets = _write_sets(tmp_path, [("o/r", 1)])
    record = _rec("o/r", 1, 3, 2)
    results = _write_results(tmp_path, [record])

    worklist = aw.build_match_audit_worklist(results, sets)

    assert len(worklist) == 1
    row = worklist[0]
    assert row["repo_base_sha"] == record["repo_base_sha"]
    assert row["repo_head_sha"] == record["repo_head_sha"]
    assert len(row["record_fingerprint"]) == 64
    assert [pair["comment_index"] for pair in row["pairs"]] == [0, 1]
    assert [pair["issue_id"] for pair in row["pairs"]] == ["g0", "g1"]
    assert row["pairs"][0]["ground_truth"]["description"] == "d"

    verdicts = [
        {
            "repo": row["repo"],
            "number": row["number"],
            "record_fingerprint": row["record_fingerprint"],
            "comment_index": pair["comment_index"],
            "issue_id": pair["issue_id"],
            "repo_base_sha": row["repo_base_sha"],
            "repo_head_sha": row["repo_head_sha"],
            "verdict": "same",
            "evidence": "The paired claims describe the same finding at this head SHA.",
        }
        for pair in row["pairs"]
    ]
    assert aw.validate_match_audit(worklist, verdicts) == []
    stale = [{**verdicts[0], "repo_head_sha": "d" * 40}, verdicts[1]]
    assert any("head SHA" in error for error in aw.validate_match_audit(worklist, stale))


def test_empty_matched_audit_worklist_creates_canonical_empty_union(tmp_path):
    sets = _write_sets(tmp_path, [("o/r", 1)])
    results = _write_results(tmp_path, [_rec("o/r", 1, 2, 0)])
    out_dir = tmp_path / "matched-audit"

    assert aw.main([
        "matched-worklist", "--results", str(results), "--sets", str(sets),
        "--out-dir", str(out_dir),
    ]) == 0

    verdict_union = out_dir / "match-verdicts.jsonl"
    assert verdict_union.exists()
    assert verdict_union.read_text() == ""


def test_matched_worklist_does_not_truncate_verdict_symlink_inserted_after_directory_check(
    tmp_path, monkeypatch
):
    sets = _write_sets(tmp_path, [("o/r", 1)])
    results = _write_results(tmp_path, [_rec("o/r", 1, 2, 1)])
    out_dir = tmp_path / "matched-audit"
    target = tmp_path / "human-verdicts.jsonl"
    target.write_text("preserve this verdict\n")
    real_prepare = aw._prepare_fresh_output_dir

    def prepare_then_insert_symlink(path):
        prepared = real_prepare(path)
        (prepared / "match-verdicts.jsonl").symlink_to(target)
        return prepared

    monkeypatch.setattr(aw, "_prepare_fresh_output_dir", prepare_then_insert_symlink)

    with pytest.raises(FileExistsError):
        aw.main([
            "matched-worklist", "--results", str(results), "--sets", str(sets),
            "--out-dir", str(out_dir),
        ])

    assert target.read_text() == "preserve this verdict\n"
    assert (out_dir / "match-verdicts.jsonl").is_symlink()


def test_worklist_rejects_symlink_output_directory(tmp_path):
    sets = _write_sets(tmp_path, [("o/r", 1)])
    results = _write_results(tmp_path, [_rec("o/r", 1, 2, 1)])
    target_dir = tmp_path / "empty-target"
    target_dir.mkdir()
    out_dir = tmp_path / "worklist-link"
    out_dir.symlink_to(target_dir, target_is_directory=True)

    with pytest.raises(FileExistsError, match="symlink"):
        aw.main([
            "matched-worklist", "--results", str(results), "--sets", str(sets),
            "--out-dir", str(out_dir),
        ])

    assert list(target_dir.iterdir()) == []
    assert out_dir.is_symlink()


def test_blind_worklist_adds_nonmatching_pairs_without_ground_truth_text(tmp_path):
    sets = _write_sets(tmp_path, [("o/r", 1)])
    record = _rec("o/r", 1, 2, 1)
    results = _write_results(tmp_path, [record])
    matched_worklist = aw.build_match_audit_worklist(results, sets)
    pair = matched_worklist[0]["pairs"][0]
    audit_verdicts = [{
        "repo": "o/r",
        "number": 1,
        "record_fingerprint": matched_worklist[0]["record_fingerprint"],
        "comment_index": pair["comment_index"],
        "issue_id": pair["issue_id"],
        "repo_base_sha": matched_worklist[0]["repo_base_sha"],
        "repo_head_sha": matched_worklist[0]["repo_head_sha"],
        "verdict": "different",
        "evidence": "The paired comments concern different issues at this head SHA.",
    }]
    audit_path = tmp_path / "matched-audit-verdicts.jsonl"
    audit_path.write_text("".join(json.dumps(v) + "\n" for v in audit_verdicts))

    rows = aw.build_worklist(results, sets, matched_audit_path=audit_path)

    assert [comment["comment_index"] for comment in rows[0]["comments"]] == [0, 1]
    assert all("ground_truth" not in comment for comment in rows[0]["comments"])


def test_match_audit_cli_builds_and_validates_exact_union(tmp_path, capsys):
    sets = _write_sets(tmp_path, [("o/r", 1)])
    record = _rec("o/r", 1, 2, 1)
    results = _write_results(tmp_path, [record])
    out_dir = tmp_path / "matched-audit"

    assert aw.main([
        "matched-worklist", "--results", str(results), "--sets", str(sets),
        "--out-dir", str(out_dir),
    ]) == 0
    row = json.loads((out_dir / "worklist.jsonl").read_text().splitlines()[0])
    pair = row["pairs"][0]
    verdict = {
        "repo": row["repo"],
        "number": row["number"],
        "record_fingerprint": row["record_fingerprint"],
        "comment_index": pair["comment_index"],
        "issue_id": pair["issue_id"],
        "repo_base_sha": row["repo_base_sha"],
        "repo_head_sha": row["repo_head_sha"],
        "verdict": "same",
        "evidence": "The exact pair describes the same finding at the listed head.",
    }
    verdict_path = tmp_path / "match-verdicts.jsonl"
    verdict_path.write_text(json.dumps(verdict) + "\n")

    assert aw.main([
        "validate-matched", "--out-dir", str(out_dir), "--results", str(results),
        "--sets", str(sets), "--verdicts", str(verdict_path),
    ]) == 0
    assert "matched audit valid: 1 pairs" in capsys.readouterr().out


def test_worklist_cli_refuses_stale_output_directory(tmp_path):
    sets = _write_sets(tmp_path, [("o/r", 1)])
    results = _write_results(tmp_path, [_rec("o/r", 1, 2, 0)])
    out_dir = tmp_path / "stale-adjudication"
    out_dir.mkdir()
    (out_dir / "shard-99-verdicts.jsonl").write_text("stale\n")

    with pytest.raises(FileExistsError, match="fresh output directory"):
        aw.main([
            "worklist", "--results", str(results), "--sets", str(sets),
            "--out-dir", str(out_dir),
        ])


def test_build_worklist_keeps_unmatched_comment_with_duplicate_title(tmp_path):
    sets = _write_sets(tmp_path, [("o/r", 1)])
    matched = {"path": "a.py", "line": 1, "title": "duplicate", "body": "matched"}
    unmatched = {
        "path": "a.py",
        "line": 2,
        "title": "duplicate",
        "body": "unmatched",
    }
    results = _write_results(
        tmp_path,
        [
            {
                "repo": "o/r",
                "number": 1,
                "status": "ok",
                "title": "PR",
                "engine_comments": [matched, unmatched],
                "matched": [{"comment": matched, "issue_id": "g1"}],
            }
        ],
    )

    rows = aw.build_worklist(results, sets)

    assert len(rows) == 1
    assert (rows[0]["repo"], rows[0]["number"], rows[0]["pr_title"]) == (
        "o/r",
        1,
        "PR",
    )
    assert len(rows[0]["record_fingerprint"]) == 64
    assert rows[0]["comments"] == [{**unmatched, "comment_index": 1}]


def test_build_worklist_refuses_duplicate_unmatched_titles(tmp_path):
    sets = _write_sets(tmp_path, [("o/r", 1)])
    duplicate = {"path": "a.py", "line": 1, "title": "duplicate", "body": "b"}
    results = _write_results(
        tmp_path,
        [
            {
                "repo": "o/r",
                "number": 1,
                "status": "ok",
                "title": "PR",
                "engine_comments": [duplicate, {**duplicate, "line": 2}],
                "matched": [],
            }
        ],
    )

    with pytest.raises(SystemExit, match="duplicate unmatched comment title"):
        aw.build_worklist(results, sets)


def test_build_worklist_refuses_missing_source_refs(tmp_path):
    sets = _write_sets(tmp_path, [("o/r", 1)])
    results = _write_results(
        tmp_path,
        [{**_rec("o/r", 1, 1, 0), "repo_base_sha": ""}],
    )
    with pytest.raises(SystemExit, match="lacks valid base/head SHAs"):
        aw.build_worklist(results, sets)


def test_build_worklist_refuses_unscored_weak_pr(tmp_path):
    sets = _write_sets(tmp_path, [("o/r", 1), ("o/r", 2)])
    results = _write_results(tmp_path, [_rec("o/r", 1, 1, 0)])
    with pytest.raises(SystemExit, match="o/r#2 has no scored"):
        aw.build_worklist(results, sets)


def test_validate_rejects_verdict_after_record_changes_with_same_title(tmp_path):
    sets = _write_sets(tmp_path, [("o/r", 1)])
    old_comment = {"path": "a.py", "line": 1, "title": "same", "body": "old"}
    old_results = _write_results(
        tmp_path,
        [
            {
                "repo": "o/r",
                "number": 1,
                "status": "ok",
                "title": "PR",
                "engine_comments": [old_comment],
                "matched": [],
            }
        ],
    )
    old_row = aw.build_worklist(old_results, sets)[0]
    old_verdict = {
        "repo": "o/r",
        "number": 1,
        "repo_base_sha": old_row["repo_base_sha"],
        "repo_head_sha": old_row["repo_head_sha"],
        "record_fingerprint": old_row["record_fingerprint"],
        "comment_index": old_row["comments"][0]["comment_index"],
        "title": "same",
        "verdict": "tp",
        "evidence": "checked old source",
    }

    changed_comment = {**old_comment, "line": 2, "body": "new"}
    new_results = _write_results(
        tmp_path,
        [
            {
                "repo": "o/r",
                "number": 1,
                "status": "ok",
                "title": "PR",
                "engine_comments": [changed_comment],
                "matched": [],
            }
        ],
    )
    new_worklist = aw.build_worklist(new_results, sets)

    errors = aw.validate(new_worklist, [old_verdict])

    assert any("outside the worklist" in error for error in errors)
    assert any("with no verdict" in error for error in errors)


def test_validate_cli_rejects_old_worklist_against_current_results(tmp_path, capsys):
    sets = _write_sets(tmp_path, [("o/r", 1)])
    old_comment = {"path": "a.py", "line": 1, "title": "same", "body": "old"}
    new_comment = {**old_comment, "line": 2, "body": "new"}
    old_results = _write_results(
        tmp_path,
        [
            {
                "repo": "o/r",
                "number": 1,
                "status": "ok",
                "title": "PR",
                "engine_comments": [old_comment],
                "matched": [],
            }
        ],
        name="old-results.jsonl",
    )
    current_results = _write_results(
        tmp_path,
        [
            {
                "repo": "o/r",
                "number": 1,
                "status": "ok",
                "title": "PR",
                "engine_comments": [new_comment],
                "matched": [],
            }
        ],
        name="current-results.jsonl",
    )
    out_dir = tmp_path / "adj"
    assert (
        aw.main(
            [
                "worklist",
                "--results",
                str(old_results),
                "--sets",
                str(sets),
                "--out-dir",
                str(out_dir),
            ]
        )
        == 0
    )
    old_row = json.loads((out_dir / "worklist.jsonl").read_text().splitlines()[0])
    verdicts = tmp_path / "old-verdicts.jsonl"
    verdicts.write_text(
        json.dumps(
            {
                "repo": "o/r",
                "number": 1,
                "repo_base_sha": old_row["repo_base_sha"],
                "repo_head_sha": old_row["repo_head_sha"],
                "record_fingerprint": old_row["record_fingerprint"],
                "comment_index": old_row["comments"][0]["comment_index"],
                "title": "same",
                "verdict": "tp",
                "evidence": "old source",
            }
        )
        + "\n"
    )
    assert (
        aw.main(
            [
                "validate",
                "--out-dir",
                str(out_dir),
                "--results",
                str(old_results),
                "--sets",
                str(sets),
                "--verdicts",
                str(verdicts),
            ]
        )
        == 0
    )
    capsys.readouterr()

    try:
        rc = aw.main(
            [
                "validate",
                "--out-dir",
                str(out_dir),
                "--results",
                str(current_results),
                "--sets",
                str(sets),
                "--verdicts",
                str(verdicts),
            ]
        )
    except SystemExit as exc:
        rc = exc.code

    assert rc == 1
    assert "does not match current scored results" in capsys.readouterr().err


def test_shard_never_splits_a_pr(tmp_path):
    rows = [
        {"repo": "o/r", "number": i, "comments": [{"title": "x"}] * 5} for i in range(5)
    ]  # 25 comments, size 12 -> 3 shards
    shards_ = aw.shard(rows, 12)
    assert [len(s) for s in shards_] == [2, 2, 1]
    seen = [r["number"] for s in shards_ for r in s]
    assert seen == [0, 1, 2, 3, 4]  # set order kept, no PR split


def _wl_row(repo, number, titles):
    return {
        "repo": repo,
        "number": number,
        "repo_base_sha": "b" * 40,
        "repo_head_sha": "c" * 40,
        "record_fingerprint": f"fp-{repo}-{number}",
        "comments": [
            {"comment_index": index, "title": title}
            for index, title in enumerate(titles)
        ],
    }


def _v(repo, number, title, comment_index, verdict="tp", evidence="checked the source"):
    return {
        "repo": repo,
        "number": number,
        "repo_base_sha": "b" * 40,
        "repo_head_sha": "c" * 40,
        "record_fingerprint": f"fp-{repo}-{number}",
        "comment_index": comment_index,
        "title": title,
        "verdict": verdict,
        "evidence": evidence,
    }


def test_validate_passes_exact_union():
    wl = [_wl_row("o/r", 1, ["a", "b"]), _wl_row("o/r", 2, ["c"])]
    rows = [
        _v("o/r", 1, "a", 0),
        _v("o/r", 1, "b", 1),
        _v("o/r", 2, "c", 0),
    ]
    assert aw.validate(wl, rows) == []


def test_validate_refuses_duplicate_title_identity():
    wl = [
        {
            "repo": "o/r",
            "number": 1,
            "repo_base_sha": "b" * 40,
            "repo_head_sha": "c" * 40,
            "record_fingerprint": "record-1",
            "comments": [
                {"comment_index": 3, "title": "duplicate"},
                {"comment_index": 7, "title": "duplicate"},
            ],
        }
    ]
    verdict = {
        "repo": "o/r",
        "number": 1,
        "repo_base_sha": "b" * 40,
        "repo_head_sha": "c" * 40,
        "record_fingerprint": "record-1",
        "comment_index": 3,
        "title": "duplicate",
        "verdict": "tp",
        "evidence": "checked source",
    }

    errors = aw.validate(wl, [verdict])
    assert any("duplicate title identity" in error for error in errors)


def test_validate_rejects_verdict_from_stale_record_fingerprint():
    worklist = [
        {
            "repo": "o/r",
            "number": 1,
            "repo_base_sha": "b" * 40,
            "repo_head_sha": "c" * 40,
            "record_fingerprint": "new-record",
            "comments": [{"comment_index": 0, "title": "same title"}],
        }
    ]
    stale_verdict = {
        "repo": "o/r",
        "number": 1,
        "repo_base_sha": "b" * 40,
        "repo_head_sha": "c" * 40,
        "record_fingerprint": "old-record",
        "comment_index": 0,
        "title": "same title",
        "verdict": "tp",
        "evidence": "checked source",
    }

    errors = aw.validate(worklist, [stale_verdict])

    assert any("outside the worklist" in error for error in errors)
    assert any("with no verdict" in error for error in errors)


def test_validate_rejects_every_short_union_class():
    wl = [_wl_row("o/r", 1, ["a", "b"])]
    full = [_v("o/r", 1, "a", 0), _v("o/r", 1, "b", 1)]

    errs = aw.validate(wl, full + [_v("o/r", 1, "a", 0)])
    assert any("judged more than once" in e for e in errs)

    errs = aw.validate(wl, full + [_v("o/r", 1, "zzz", 2)])
    assert any("outside the worklist" in e for e in errs)

    errs = aw.validate(wl, full[:1])
    assert any("with no verdict" in e for e in errs)

    errs = aw.validate(
        wl,
        [_v("o/r", 1, "a", 0, verdict="maybe"), _v("o/r", 1, "b", 1)],
    )
    assert any("tp|hedge|noise" in e for e in errs)

    errs = aw.validate(
        wl,
        [_v("o/r", 1, "a", 0, evidence="  "), _v("o/r", 1, "b", 1)],
    )
    assert any("empty evidence" in e for e in errs)
