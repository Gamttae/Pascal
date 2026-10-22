"""TDD for eval.store: versioned SQLite score storage."""
import json
import sqlite3
import threading

import pytest

from eval import benchmark as bench, store
from eval.comment_match import record_fingerprint
from eval.manifest_identity import keyset_identity


def _rec(repo, number, comments, matched, gt, matched_gt,
         status="ok", model="z-ai/glm-5.3-flash"):
    engine_comments = [
        {
            "path": "a.py",
            "line": 10,
            "severity": "blocker",
            "category": "correctness",
            "title": f"c{i}",
            "body": "b",
            "confidence": 0.8,
        }
        for i in range(comments)
    ]
    return {
        "repo": repo,
        "number": number,
        "repo_base_sha": "b" * 40,
        "repo_head_sha": "c" * 40,
        "status": status,
        "model": model,
        "min_confidence": 0.5,
        "reasoning": "medium",
        "title": "t",
        "engine_comments": engine_comments,
        "matched": [
            {"comment": engine_comments[i], "issue_id": f"g{i}"} for i in range(matched)
        ],
        "gt_issues": [
            {
                "id": f"g{i}",
                "kind": "line",
                "severity": "inline",
                "title": f"h{i}",
                "description": "d",
                "files": ["a.py"],
                "matched": i < matched_gt,
            }
            for i in range(gt)
        ],
        "metrics": {
            "engine_comments": comments,
            "matched": matched,
            "nits": 0,
            "gt_issues": gt,
            "matched_gt": matched_gt,
            "precision": (matched / comments) if comments else 0.0,
            "recall": (matched_gt / gt) if gt else 0.0,
        },
    }


def _write(tmp_path, recs, name="results.jsonl"):
    p = tmp_path / name
    p.write_text("".join(json.dumps(r) + "\n" for r in recs))
    return p


def _write_verdicts(tmp_path, db, version, rows, name="verdicts.jsonl"):
    conn = store.connect(db)
    try:
        identities = {}
        for repo, number, title, fingerprint, comment_index, base_sha, head_sha in conn.execute(
            """SELECT e.repo, e.number, e.title, p.record_fingerprint,
                      e.comment_index, p.repo_base_sha, p.repo_head_sha
               FROM engine_comments e JOIN prs p
                 ON p.version = e.version AND p.repo = e.repo AND p.number = e.number
               WHERE e.version = ?""",
            (version,),
        ):
            identities.setdefault(
                (repo, number, title),
                {
                    "record_fingerprint": fingerprint,
                    "comment_index": comment_index,
                    "repo_base_sha": base_sha,
                    "repo_head_sha": head_sha,
                },
            )
    finally:
        conn.close()
    enriched = [
        {
            **row,
            **identities.get(
                (row.get("repo"), row.get("number"), row.get("title")), {}
            ),
        }
        for row in rows
    ]
    p = tmp_path / name
    p.write_text("".join(json.dumps(row) + "\n" for row in enriched))
    return p


def test_ingest_and_aggregate(tmp_path):
    db = tmp_path / "scores.db"
    p = _write(tmp_path, [
        _rec("o/r", 1, comments=3, matched=2, gt=5, matched_gt=2),
        _rec("o/r", 2, comments=0, matched=0, gt=4, matched_gt=0),
        _rec("o/r", 3, comments=2, matched=0, gt=0, matched_gt=0,
             status="no-ground-truth"),
    ])
    assert store.ingest(p, "v1", db) == 3
    agg = store.aggregate(db, "v1")
    assert agg["records"] == 3
    assert agg["scored"] == 2 and agg["no_ground_truth"] == 1
    assert agg["engine_comments"] == 3 and agg["matched"] == 2
    assert agg["precision"] == 2 / 3
    assert agg["gt_issues"] == 9 and agg["matched_gt"] == 2
    assert agg["recall"] == 2 / 9
    assert agg["zero_comment_prs"] == 1
    assert agg["repos"] == 1


def test_ingest_rejects_incomplete_success_before_mutating_store(tmp_path):
    db = tmp_path / "scores.db"
    results = _write(tmp_path, [{
        "repo": "o/r",
        "number": 1,
        "status": "ok",
        "repo_base_sha": "b" * 40,
        "repo_head_sha": "c" * 40,
        "engine_comments": [],
        "matched": [],
        "gt_issues": [],
        "metrics": {
            "engine_comments": 1,
            "matched": 1,
            "nits": 0,
            "gt_issues": 1,
            "matched_gt": 1,
            "precision": 1.0,
            "recall": 1.0,
        },
    }])

    with pytest.raises(ValueError, match="invalid status=ok score record"):
        store.ingest(results, "v1", db)

    assert not db.exists()


def test_ingest_persists_matched_issue_identity_by_comment_index(tmp_path):
    db = tmp_path / "scores.db"
    record = _rec("o/r", 1, comments=2, matched=1, gt=2, matched_gt=1)
    store.ingest(_write(tmp_path, [record]), "v1", db)

    conn = store.connect(db)
    try:
        rows = conn.execute(
            "SELECT comment_index, matched, matched_issue_id FROM engine_comments "
            "WHERE version = 'v1' ORDER BY comment_index"
        ).fetchall()
    finally:
        conn.close()

    assert rows == [(0, 1, "g0"), (1, 0, None)]


def test_ingest_match_audits_requires_exact_matched_pair_identity(tmp_path):
    db = tmp_path / "scores.db"
    record = _rec("o/r", 1, comments=2, matched=1, gt=2, matched_gt=1)
    store.ingest(_write(tmp_path, [record]), "v1", db)
    audit = {
        "repo": "o/r",
        "number": 1,
        "record_fingerprint": record_fingerprint(record),
        "comment_index": 0,
        "issue_id": "g0",
        "repo_base_sha": record["repo_base_sha"],
        "repo_head_sha": record["repo_head_sha"],
        "verdict": "same",
        "evidence": "The comments identify the same finding at the pinned head.",
    }
    audit_path = _write(tmp_path, [audit], name="match-audit.jsonl")

    assert store.ingest_match_adjudications(audit_path, "v1", db) == 1
    conn = store.connect(db)
    try:
        row = conn.execute(
            "SELECT issue_id, verdict, repo_base_sha, repo_head_sha "
            "FROM match_adjudications WHERE version = 'v1'"
        ).fetchone()
    finally:
        conn.close()
    assert row == ("g0", "same", record["repo_base_sha"], record["repo_head_sha"])

    bad_audit = {**audit, "issue_id": "wrong-issue"}
    bad_path = _write(tmp_path, [bad_audit], name="wrong-match-audit.jsonl")
    with pytest.raises(ValueError, match="issue id mismatch"):
        store.ingest_match_adjudications(bad_path, "v1", db)


def test_false_match_is_reclassified_and_blindly_adjudicated(tmp_path):
    db = tmp_path / "scores.db"
    sets = tmp_path / "sets"
    sets.mkdir()
    (sets / "weak.jsonl").write_text(
        json.dumps({"repo": "o/r", "number": 1, "stratum": "A"}) + "\n"
    )
    (sets / "strong.jsonl").write_text("")
    record = _rec("o/r", 1, comments=2, matched=1, gt=2, matched_gt=1)
    results = _write(tmp_path, [record])
    store.ingest(results, "v1", db)
    pair_audit = {
        "repo": "o/r",
        "number": 1,
        "record_fingerprint": record_fingerprint(record),
        "comment_index": 0,
        "issue_id": "g0",
        "repo_base_sha": record["repo_base_sha"],
        "repo_head_sha": record["repo_head_sha"],
        "verdict": "different",
        "evidence": "The specific engine and human comments describe different issues.",
    }
    pair_path = _write(tmp_path, [pair_audit], name="pair-audit.jsonl")
    store.ingest_match_adjudications(pair_path, "v1", db)
    blind = _write_verdicts(
        tmp_path,
        db,
        "v1",
        [
            {"repo": "o/r", "number": 1, "title": "c0", "verdict": "tp"},
            {"repo": "o/r", "number": 1, "title": "c1", "verdict": "noise"},
        ],
        name="blind-verdicts.jsonl",
    )
    store.ingest_adjudications(blind, "v1", db)

    gates = store.gates(db, "v1", sets)
    true_precision = next(row for row in gates["rows"] if row["gate"].startswith("true precision"))

    assert gates["matched_audit_complete"] is True
    assert gates["weak_matched"] == 0
    assert gates["weak_unmatched"] == 2
    assert gates["adjudicated"] == 2
    assert true_precision["measured"] == 0.5


def test_strong_precision_excludes_pair_audits_marked_different(tmp_path):
    db = tmp_path / "scores.db"
    sets = tmp_path / "sets"
    sets.mkdir()
    (sets / "weak.jsonl").write_text("")
    (sets / "strong.jsonl").write_text(
        json.dumps({"repo": "s/lib", "number": 1}) + "\n"
    )
    record = _rec("s/lib", 1, comments=2, matched=1, gt=2, matched_gt=1)
    store.ingest(_write(tmp_path, [record]), "v1", db)
    pair = {
        "repo": "s/lib",
        "number": 1,
        "record_fingerprint": record_fingerprint(record),
        "comment_index": 0,
        "issue_id": "g0",
        "repo_base_sha": record["repo_base_sha"],
        "repo_head_sha": record["repo_head_sha"],
        "verdict": "different",
        "evidence": "The pair discusses unrelated defects at the pinned head.",
    }
    store.ingest_match_adjudications(
        _write(tmp_path, [pair], name="strong-pair-audit.jsonl"), "v1", db
    )

    gates = store.gates(db, "v1", sets)
    strong = next(row for row in gates["rows"] if row["gate"].startswith("strong-set"))

    assert gates["matched_audit_complete"] is True
    assert gates["strong_precision"] == 0.0
    assert strong["pass"] is False


def test_final_goal_report_requires_complete_pinned_population(tmp_path):
    db = tmp_path / "scores.db"
    record = _rec("o/r", 1, comments=2, matched=1, gt=2, matched_gt=1)
    store.ingest(_write(tmp_path, [record]), "v1", db)
    pair = {
        "repo": "o/r",
        "number": 1,
        "record_fingerprint": record_fingerprint(record),
        "comment_index": 0,
        "issue_id": "g0",
        "repo_base_sha": record["repo_base_sha"],
        "repo_head_sha": record["repo_head_sha"],
        "verdict": "same",
        "evidence": "The exact pair identifies the same source finding.",
    }
    store.ingest_match_adjudications(
        _write(tmp_path, [pair], name="pair-audit.jsonl"), "v1", db
    )
    store.ingest_adjudications(
        _write_verdicts(
            tmp_path,
            db,
            "v1",
            [{"repo": "o/r", "number": 1, "title": "c1", "verdict": "tp"}],
        ),
        "v1",
        db,
    )
    manifest = _write(
        tmp_path,
        [{
            "repo": "o/r", "number": 1,
            "base_sha": record["repo_base_sha"],
            "head_sha": record["repo_head_sha"],
        }],
        name="full-manifest.jsonl",
    )

    identity = {"name": "test-full-population", **keyset_identity([("o/r", 1)])}
    identity_path = tmp_path / "corpus-identity.json"
    identity_path.write_text(json.dumps(identity) + "\n")
    report = store.final_goals(
        db, "v1", manifest, corpus_identity_path=identity_path
    )

    assert report["status"] == "met"
    assert report["population_total"] == 1
    assert report["true_precision"] == 1.0
    assert report["corpus_recall"] == 0.5
    assert report["noise_rate"] == 0.0
    assert store.main([
        "--db", str(db), "goals", "--version", "v1", "--manifest", str(manifest),
        "--corpus-identity", str(identity_path),
    ]) == 0

    incomplete = _write(
        tmp_path,
        [
            {"repo": "o/r", "number": 1,
             "base_sha": record["repo_base_sha"], "head_sha": record["repo_head_sha"]},
            {"repo": "o/r", "number": 2,
             "base_sha": "d" * 40, "head_sha": "e" * 40},
        ],
        name="incomplete-full-manifest.jsonl",
    )
    incomplete_identity = {
        "name": "test-full-population",
        **keyset_identity([("o/r", 1), ("o/r", 2)]),
    }
    incomplete_identity_path = tmp_path / "incomplete-corpus-identity.json"
    incomplete_identity_path.write_text(json.dumps(incomplete_identity) + "\n")
    report = store.final_goals(
        db, "v1", incomplete, corpus_identity_path=incomplete_identity_path
    )
    assert report["status"] == "unevaluable"
    assert all(row["pass"] is None for row in report["rows"])


def test_ingest_adjudications_rejects_mismatched_source_refs(tmp_path):
    db = tmp_path / "scores.db"
    record = _rec("o/r", 1, comments=1, matched=0, gt=1, matched_gt=0)
    results = _write(tmp_path, [record])
    store.ingest(results, "v1", db)
    verdict = {
        "repo": "o/r",
        "number": 1,
        "title": "c0",
        "verdict": "tp",
        "evidence": "Verified against the pinned head SHA.",
        "record_fingerprint": record_fingerprint(record),
        "comment_index": 0,
        "repo_base_sha": record["repo_base_sha"],
        "repo_head_sha": "d" * 40,
    }
    verdicts = _write(tmp_path, [verdict], name="wrong-source-verdict.jsonl")

    with pytest.raises(ValueError, match="head SHA mismatch"):
        store.ingest_adjudications(verdicts, "v1", db)


def test_ingest_idempotent(tmp_path):
    db = tmp_path / "scores.db"
    p = _write(tmp_path, [_rec("o/r", 1, comments=3, matched=2, gt=5, matched_gt=2)])
    store.ingest(p, "v1", db)
    store.ingest(p, "v1", db)          # re-ingest replaces, not duplicates
    agg = store.aggregate(db, "v1")
    assert agg["records"] == 1 and agg["engine_comments"] == 3
    assert len(store.versions(db)) == 1


def test_connect_migrates_identity_columns_without_replacing_legacy_rows(tmp_path):
    db = tmp_path / "legacy.db"
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE prs(version TEXT, repo TEXT, number INTEGER);
        CREATE TABLE engine_comments(
            version TEXT, repo TEXT, number INTEGER, path TEXT, line INTEGER,
            severity TEXT, category TEXT, title TEXT, body TEXT,
            confidence REAL, matched INTEGER NOT NULL
        );
        CREATE TABLE gt_issues(
            version TEXT, repo TEXT, number INTEGER, id TEXT, kind TEXT,
            severity TEXT, title TEXT, description TEXT, files TEXT,
            matched INTEGER NOT NULL
        );
        CREATE TABLE adjudications(
            version TEXT, repo TEXT, number INTEGER, comment_title TEXT,
            verdict TEXT, evidence TEXT,
            PRIMARY KEY(version, repo, number, comment_title)
        );
        """
    )
    conn.execute("INSERT INTO prs VALUES ('legacy', 'o/r', 1)")
    conn.execute(
        "INSERT INTO engine_comments(version, repo, number, severity, title, matched) "
        "VALUES ('legacy', 'o/r', 1, 'blocker', 'same', 0)"
    )
    conn.execute(
        "INSERT INTO adjudications VALUES ('legacy', 'o/r', 1, 'same', 'tp', 'old evidence')"
    )
    conn.execute(
        "INSERT INTO gt_issues VALUES "
        "('legacy', 'o/r', 1, 'g0', 'line', 'medium', 'old issue', 'description', '[]', 0)"
    )
    conn.commit()
    conn.close()

    conn = store.connect(db)
    try:
        assert "record_fingerprint" in {
            row[1] for row in conn.execute("PRAGMA table_info(prs)")
        }
        assert {"repo_base_sha", "repo_head_sha"} <= {
            row[1] for row in conn.execute("PRAGMA table_info(prs)")
        }
        assert "comment_index" in {
            row[1] for row in conn.execute("PRAGMA table_info(engine_comments)")
        }
        assert {"record_fingerprint", "comment_index"} <= {
            row[1] for row in conn.execute("PRAGMA table_info(adjudications)")
        }
        assert {"repo_base_sha", "repo_head_sha"} <= {
            row[1] for row in conn.execute("PRAGMA table_info(adjudications)")
        }
        assert "line" in {
            row[1] for row in conn.execute("PRAGMA table_info(gt_issues)")
        }
        assert conn.execute(
            "SELECT id, title, matched, line FROM gt_issues"
        ).fetchone() == ("g0", "old issue", 0, None)
        assert conn.execute("SELECT version, repo, number FROM prs").fetchone() == (
            "legacy",
            "o/r",
            1,
        )
        assert conn.execute(
            "SELECT comment_title, verdict FROM adjudications"
        ).fetchone() == ("same", "tp")
    finally:
        conn.close()
    summary = store.adjudication_summary(db, "legacy")
    assert summary["total"] == 0 and summary["unverified_total"] == 1


def test_ingest_marks_only_the_exact_duplicate_title_comment_matched(tmp_path):
    db = tmp_path / "scores.db"
    matched = {
        "path": "a.py",
        "line": 10,
        "severity": "major",
        "category": "correctness",
        "title": "duplicate",
        "body": "matched body",
        "confidence": 0.9,
    }
    unmatched = {**matched, "line": 20, "body": "unmatched body"}
    rec = {
        "repo": "o/r",
        "number": 1,
        "repo_base_sha": "b" * 40,
        "repo_head_sha": "c" * 40,
        "status": "ok",
        "engine_comments": [matched, unmatched],
        "matched": [{"comment": matched, "issue_id": "g0"}],
        "gt_issues": [{
            "id": "g0", "kind": "line", "severity": "inline", "title": "Issue",
            "description": "Finding", "files": ["a.py"], "matched": True,
        }],
        "metrics": {
            "engine_comments": 2, "matched": 1, "nits": 0,
            "gt_issues": 1, "matched_gt": 1, "precision": 0.5, "recall": 1.0,
        },
    }

    store.ingest(_write(tmp_path, [rec]), "v1", db)
    conn = store.connect(db)
    try:
        flags = conn.execute(
            "SELECT matched FROM engine_comments ORDER BY line"
        ).fetchall()
    finally:
        conn.close()

    assert flags == [(1,), (0,)]


def _titled_rec(titles, matched=()):
    """A record with explicit engine-comment titles — verdict
    attribution and the scoped gate rates are keyed on them."""
    engine_comments = [
        {
            "path": "a.py",
            "line": 10,
            "severity": "blocker",
            "category": "correctness",
            "title": t,
            "body": "b",
            "confidence": 0.8,
        }
        for t in titles
    ]
    matched_titles = list(matched)
    matched_rows = []
    for comment in engine_comments:
        if comment["title"] in matched_titles:
            matched_titles.remove(comment["title"])
            matched_rows.append({"comment": comment, "issue_id": f"g{len(matched_rows)}"})
    return {
        "repo": "o/r",
        "number": 1,
        "repo_base_sha": "b" * 40,
        "repo_head_sha": "c" * 40,
        "status": "ok",
        "title": "t",
        "engine_comments": engine_comments,
        "matched": matched_rows,
        "gt_issues": [
            {
                "id": f"g{i}",
                "kind": "line",
                "severity": "inline",
                "title": f"h{i}",
                "description": "d",
                "files": ["a.py"],
                "matched": i < len(matched_rows),
            }
            for i in range(4)
        ],
        "metrics": {
            "engine_comments": len(titles),
            "matched": len(matched_rows),
            "nits": 0,
            "gt_issues": 4,
            "matched_gt": len(matched_rows),
            "precision": len(matched_rows) / len(titles) if titles else 0.0,
            "recall": len(matched_rows) / 4,
        },
    }


def test_ingest_cascades_to_adjudications(tmp_path):
    """A re-ingest must drop the version's verdicts: they are keyed to
    the run's comment population, and keeping them would score the new
    run with verdicts for comments it no longer posts — the unscoped
    `adjudications` view then reports a phantom 100% tp (reproduced at
    HEAD: a verdict for a deleted comment survived the re-ingest)."""
    db = tmp_path / "scores.db"
    store.ingest(_write(tmp_path, [_titled_rec(["c0", "c1"])], "run1.jsonl"),
                 "v1", db)
    v = _write_verdicts(
        tmp_path,
        db,
        "v1",
        [{"repo": "o/r", "number": 1, "title": "c0", "verdict": "tp"}],
    )
    store.ingest_adjudications(v, "v1", db)
    assert store.adjudication_summary(db, "v1")["tp"] == 1
    # re-ingest the same version with a different comment mix (c0 gone)
    store.ingest(_write(tmp_path, [_titled_rec(["c1", "c2"])], "run2.jsonl"),
                 "v1", db)
    assert store.adjudication_summary(db, "v1") == {}


def test_ambiguous_verdict_rejected(tmp_path):
    """One verdict must map to one unmatched comment. The scoped gate
    rates join verdicts to comments BY TITLE, so a duplicated unmatched
    title counts one verdict once per matching row — manufacturing
    "full coverage" (adj == unmatched) and a pass from a single data
    point. Reproduced at HEAD: one verdict on 'dup' made gates report
    adj=2 == unmatched=2 with noise 0.0 and precision 1.0, both PASS.
    The ingest boundary refuses to attribute instead."""
    db = tmp_path / "scores.db"
    store.ingest(_write(tmp_path,
                        [_titled_rec(["c0", "dup", "dup"], matched=["c0"])],
                        "run.jsonl"), "v1", db)
    v = _write_verdicts(
        tmp_path,
        db,
        "v1",
        [{"repo": "o/r", "number": 1, "title": "dup", "verdict": "tp"}],
    )
    with pytest.raises(ValueError, match="multiple unmatched comments"):
        store.ingest_adjudications(v, "v1", db)


def test_stale_worklist_identity_rejected_by_store_import(tmp_path):
    db = tmp_path / "scores.db"
    old_record = _titled_rec(["same title"])
    stale_fingerprint = record_fingerprint(old_record)
    store.ingest(_write(tmp_path, [old_record], "old.jsonl"), "v1", db)
    changed_record = _titled_rec(["same title"])
    changed_record["engine_comments"][0]["line"] = 11
    store.ingest(_write(tmp_path, [changed_record], "current.jsonl"), "v1", db)
    verdicts = tmp_path / "stale-verdict.jsonl"
    verdicts.write_text(
        json.dumps(
            {
                "repo": "o/r",
                "number": 1,
                "title": "same title",
                "record_fingerprint": stale_fingerprint,
                "comment_index": 0,
                "verdict": "tp",
                "evidence": "checked old source",
            }
        )
        + "\n"
    )

    with pytest.raises(ValueError, match="record fingerprint"):
        store.ingest_adjudications(verdicts, "v1", db)


def test_comment_index_must_identify_verdict_title(tmp_path):
    db = tmp_path / "scores.db"
    record = _titled_rec(["first", "second"])
    store.ingest(_write(tmp_path, [record]), "v1", db)
    verdicts = _write_verdicts(
        tmp_path,
        db,
        "v1",
        [{"repo": "o/r", "number": 1, "title": "first", "verdict": "tp"}],
    )
    row = json.loads(verdicts.read_text())
    row["comment_index"] = 1
    verdicts.write_text(json.dumps(row) + "\n")

    with pytest.raises(ValueError, match="comment_index does not identify title"):
        store.ingest_adjudications(verdicts, "v1", db)


def test_current_scored_records_reject_title_only_verdicts(tmp_path):
    db = tmp_path / "scores.db"
    store.ingest(_write(tmp_path, [_titled_rec(["same title"])]), "v1", db)
    verdicts = tmp_path / "legacy-shaped.jsonl"
    verdicts.write_text(
        json.dumps({"repo": "o/r", "number": 1, "title": "same title", "verdict": "tp"})
        + "\n"
    )

    with pytest.raises(ValueError, match="record fingerprint and valid comment_index"):
        store.ingest_adjudications(verdicts, "v1", db)


def test_adjudication_summary_uses_source_index_for_same_title(tmp_path):
    db = tmp_path / "scores.db"
    matched = {
        "path": "a.py", "line": 1, "severity": "major",
        "category": "correctness", "title": "same", "body": "matched",
        "confidence": 0.9,
    }
    unmatched = {
        "path": "a.py", "line": 2, "severity": "major",
        "category": "correctness", "title": "same", "body": "unmatched",
        "confidence": 0.8,
    }
    record = {
        "repo": "o/r",
        "number": 1,
        "repo_base_sha": "b" * 40,
        "repo_head_sha": "c" * 40,
        "status": "ok",
        "engine_comments": [matched, unmatched],
        "matched": [{"comment": matched, "issue_id": "g1"}],
        "gt_issues": [{
            "id": "g1", "kind": "body", "severity": "medium",
            "title": "Issue", "description": "Description", "files": ["a.py"],
            "matched": True,
        }],
        "metrics": {
            "engine_comments": 2, "matched": 1, "nits": 0,
            "gt_issues": 1, "matched_gt": 1, "precision": 0.5, "recall": 1.0,
        },
    }
    store.ingest(_write(tmp_path, [record]), "v1", db)

    for comment_index, expected_total in ((0, 0), (1, 1)):
        row = {
            "repo": "o/r",
            "number": 1,
            "repo_base_sha": record["repo_base_sha"],
            "repo_head_sha": record["repo_head_sha"],
            "title": "same",
            "record_fingerprint": record_fingerprint(record),
            "comment_index": comment_index,
            "verdict": "tp",
            "evidence": "checked source",
        }
        verdicts = tmp_path / f"same-title-{comment_index}.jsonl"
        verdicts.write_text(json.dumps(row) + "\n")
        store.ingest_adjudications(verdicts, "v1", db)
        summary = store.adjudication_summary(db, "v1", {("o/r", 1)})
        assert summary.get("total", 0) == expected_total


def test_legacy_title_only_verdict_is_excluded_and_reported(tmp_path, capsys):
    db = tmp_path / "scores.db"
    store.ingest(_write(tmp_path, [_titled_rec(["same title"])]), "v1", db)
    verdicts = _write_verdicts(
        tmp_path,
        db,
        "v1",
        [{"repo": "o/r", "number": 1, "title": "same title", "verdict": "tp"}],
    )
    store.ingest_adjudications(verdicts, "v1", db)

    conn = store.connect(db)
    try:
        with conn:
            conn.execute(
                "UPDATE prs SET record_fingerprint = NULL WHERE version = 'v1'"
            )
            conn.execute(
                "UPDATE engine_comments SET comment_index = NULL, body = 'changed' "
                "WHERE version = 'v1'"
            )
            conn.execute(
                "UPDATE adjudications SET record_fingerprint = NULL, comment_index = NULL "
                "WHERE version = 'v1'"
            )
    finally:
        conn.close()

    summary = store.adjudication_summary(db, "v1", {("o/r", 1)})

    assert summary["total"] == 0
    assert summary["unverified_total"] == 1
    sets = tmp_path / "sets"
    sets.mkdir()
    (sets / "weak.jsonl").write_text(
        json.dumps({"repo": "o/r", "number": 1, "stratum": "A"}) + "\n"
    )
    (sets / "strong.jsonl").write_text("")
    gates = store.gates(db, "v1", sets)
    weak_quality = [
        row
        for row in gates["rows"]
        if row["gate"].startswith(("noise", "true precision"))
    ]
    assert all(row["pass"] is None for row in weak_quality)
    assert gates["adjudicated"] == 0 and gates["unverified_adjudications"] == 1
    assert store.main(["--db", str(db), "adjudications", "--version", "v1"]) == 1
    assert "1 legacy verdict" in capsys.readouterr().out
    assert (
        store.main(["--db", str(db), "gates", "--version", "v1", "--sets", str(sets)])
        == 1
    )
    assert "1 legacy verdict" in capsys.readouterr().out


def test_versions_are_isolated(tmp_path):
    db = tmp_path / "scores.db"
    store.ingest(_write(tmp_path, [
        _rec("o/r", 1, comments=3, matched=2, gt=5, matched_gt=2)], "a.jsonl"),
        "original", db)
    store.ingest(_write(tmp_path, [
        _rec("o/r", 1, comments=3, matched=3, gt=5, matched_gt=3)], "b.jsonl"),
        "rescored", db)
    assert store.aggregate(db, "original")["precision"] == 2 / 3
    assert store.aggregate(db, "rescored")["precision"] == 1.0
    assert len(store.versions(db)) == 2


def test_comment_and_issue_rows_carry_matched_flags(tmp_path):
    db = tmp_path / "scores.db"
    store.ingest(_write(tmp_path, [
        _rec("o/r", 1, comments=3, matched=1, gt=4, matched_gt=1)]), "v1", db)
    sev = dict((s, (n, m)) for s, n, m in store.by_severity(db, "v1"))
    assert sev["blocker"] == (3, 1)          # 3 blocker comments, 1 matched
    rows = store.by_repo(db, "v1")
    assert rows == [("o/r", 1, 3, 1, 4, 1)]


def test_by_model_splits_tiers(tmp_path):
    db = tmp_path / "scores.db"
    store.ingest(_write(tmp_path, [
        _rec("o/r", 1, comments=2, matched=1, gt=4, matched_gt=1),
        _rec("o/r", 2, comments=2, matched=0, gt=4, matched_gt=0,
             model="z-ai/glm-5.3-flash:floor")]), "v1", db)
    models = {m: (n, e) for m, n, e, _, _, _ in store.by_model(db, "v1")}
    assert models["z-ai/glm-5.3-flash"][1] == 2
    assert models["z-ai/glm-5.3-flash:floor"][1] == 2


def test_cli_report_and_versions(tmp_path, capsys):
    db = tmp_path / "scores.db"
    p = _write(tmp_path, [_rec("o/r", 1, comments=2, matched=1, gt=4, matched_gt=1)])
    assert store.main(["--db", str(db), "ingest", str(p), "--version", "v1"]) == 0
    capsys.readouterr()
    assert store.main(["--db", str(db), "report", "--version", "v1"]) == 0
    out = capsys.readouterr().out
    assert "mechanical precision 0.500" in out
    assert "mechanical recall 0.250" in out
    assert "o/r" in out and "blocker" in out
    assert store.main(["--db", str(db), "versions"]) == 0
    assert "v1" in capsys.readouterr().out


def test_adjudication_ingest_and_summary(tmp_path):
    db = tmp_path / "scores.db"
    store.ingest(_write(tmp_path, [
        _rec("o/r", 1, comments=2, matched=1, gt=5, matched_gt=1),
        _rec("o/r", 2, comments=1, matched=0, gt=5, matched_gt=0)]), "v1", db)
    v = _write_verdicts(
        tmp_path,
        db,
        "v1",
        [
            {
                "repo": "o/r",
                "number": 1,
                "title": "c0",
                "verdict": "tp",
                "evidence": "diff line 42",
            },
            {
                "repo": "o/r",
                "number": 1,
                "title": "c1",
                "verdict": "hedge",
                "evidence": "unverifiable from diff",
            },
            {
                "repo": "o/r",
                "number": 2,
                "title": "c0",
                "verdict": "noise",
                "evidence": "refuted: base source uses compact separators",
            },
        ],
    )
    assert store.ingest_adjudications(v, "v1", db) == 3
    s = store.adjudication_summary(db, "v1")
    assert s["total"] == 3
    assert (s["tp"], s["hedge"], s["noise"]) == (1, 1, 1)
    assert abs(s["noise_rate"] - 1 / 3) < 1e-9
    # idempotent: re-ingest replaces, not duplicates
    store.ingest_adjudications(v, "v1", db)
    assert store.adjudication_summary(db, "v1")["total"] == 3
    # versions isolated
    assert store.adjudication_summary(db, "other") == {}


def test_adjudication_reingest_of_smaller_file_removes_rows(tmp_path):
    """Re-ingesting a strictly smaller verdict file must DELETE the
    version's rows, not just upsert: a retracted verdict persisting
    from an earlier file contaminates the noise rate every Week-1 gate
    is denominated in."""
    db = tmp_path / "scores.db"
    store.ingest(_write(tmp_path, [
        _rec("o/r", 1, comments=2, matched=1, gt=5, matched_gt=1)]), "v1", db)
    two = _write_verdicts(
        tmp_path,
        db,
        "v1",
        [
            {"repo": "o/r", "number": 1, "title": "c0", "verdict": "tp"},
            {"repo": "o/r", "number": 1, "title": "c1", "verdict": "noise"},
        ],
        name="two.jsonl",
    )
    one = _write_verdicts(
        tmp_path,
        db,
        "v1",
        [{"repo": "o/r", "number": 1, "title": "c0", "verdict": "tp"}],
        name="one.jsonl",
    )
    store.ingest_adjudications(two, "v1", db)
    store.ingest_adjudications(one, "v1", db)
    s = store.adjudication_summary(db, "v1")
    assert s["total"] == 1 and s["tp"] == 1 and s["noise"] == 0


def test_adjudication_validation_is_serialized_with_score_reingest(
    tmp_path, monkeypatch
):
    """Hold the stale importer after validation and prove writers block."""
    db = tmp_path / "scores.db"
    stale_record = _rec("o/r", 1, comments=1, matched=0, gt=1, matched_gt=0)
    stale_record["engine_comments"][0]["body"] = "old scored content"
    store.ingest(_write(tmp_path, [stale_record], "old.jsonl"), "v1", db)
    stale_verdicts = _write_verdicts(
        tmp_path,
        db,
        "v1",
        [{"repo": "o/r", "number": 1, "title": "c0", "verdict": "tp"}],
        name="stale-verdicts.jsonl",
    )
    replacement_record = _rec("o/r", 1, comments=1, matched=0, gt=1, matched_gt=0)
    replacement_record["engine_comments"][0]["body"] = "new scored content"
    replacement_path = _write(tmp_path, [replacement_record], "replacement.jsonl")

    stale_at_validation = threading.Event()
    release_stale = threading.Event()
    failures = []
    real_connect = store.connect

    class PausingConnection:
        def __init__(self, inner):
            self.inner = inner

        def execute(self, sql, parameters=()):
            if sql.lstrip().upper().startswith(
                "SELECT REPO, NUMBER, TITLE FROM ENGINE_COMMENTS"
            ):
                stale_at_validation.set()
                if not release_stale.wait(5):
                    raise TimeoutError("stale verdict importer was not released")
            return self.inner.execute(sql, parameters)

        def __enter__(self):
            self.inner.__enter__()
            return self

        def __exit__(self, *args):
            return self.inner.__exit__(*args)

        def close(self):
            self.inner.close()

    def tracked_connect(db_path=store.DEFAULT_DB):
        inner = real_connect(db_path)
        if threading.current_thread().name == "stale-adjudication":
            return PausingConnection(inner)
        return inner

    monkeypatch.setattr(store, "connect", tracked_connect)

    def run_stale_import():
        try:
            store.ingest_adjudications(stale_verdicts, "v1", db)
        except Exception as exc:  # captured for assertion in the parent thread
            failures.append(exc)

    stale_thread = threading.Thread(
        target=run_stale_import, name="stale-adjudication"
    )
    stale_thread.start()
    try:
        assert stale_at_validation.wait(5), (
            "stale import did not reach its first comment-identity validation read"
        )
        probe = sqlite3.connect(str(db), timeout=0)
        try:
            try:
                probe.execute("BEGIN IMMEDIATE")
                write_lock_available = True
            except sqlite3.OperationalError as exc:
                assert "locked" in str(exc).lower()
                write_lock_available = False
            if write_lock_available:
                probe.rollback()
        finally:
            probe.close()
        assert not write_lock_available, (
            "adjudication import must hold the write lock from validation through replacement"
        )
    finally:
        release_stale.set()
        stale_thread.join(5)
    assert not stale_thread.is_alive()
    assert not failures

    store.ingest(replacement_path, "v1", db)
    fresh_verdicts = _write_verdicts(
        tmp_path,
        db,
        "v1",
        [{"repo": "o/r", "number": 1, "title": "c0", "verdict": "tp"}],
        name="fresh-verdicts.jsonl",
    )
    store.ingest_adjudications(fresh_verdicts, "v1", db)

    conn = store.connect(db)
    try:
        current_fingerprint = conn.execute(
            "SELECT record_fingerprint FROM prs WHERE version = 'v1' AND repo = 'o/r' AND number = 1"
        ).fetchone()[0]
        verdict_fingerprint = conn.execute(
            "SELECT record_fingerprint FROM adjudications WHERE version = 'v1' AND repo = 'o/r' AND number = 1"
        ).fetchone()[0]
    finally:
        conn.close()
    assert verdict_fingerprint == current_fingerprint


def test_adjudication_rejects_phantom_verdict(tmp_path):
    """A verdict for a comment that was never posted is a typo or a
    fabrication; it must raise, not silently add a data point to the
    noise rate every gate is denominated in."""
    db = tmp_path / "scores.db"
    store.ingest(_write(tmp_path, [
        _rec("o/r", 1, comments=2, matched=1, gt=4, matched_gt=1)]), "v1", db)
    v = tmp_path / "phantom.jsonl"
    v.write_text(json.dumps(
        {"repo": "totally/fake", "number": 99999, "title": "does not exist",
         "verdict": "noise"}) + "\n")
    try:
        store.ingest_adjudications(v, "v1", db)
    except ValueError as e:
        assert "not in engine_comments" in str(e)
    else:
        raise AssertionError("phantom verdict must be rejected")
    # a real comment's verdict still ingests cleanly
    good = _write_verdicts(
        tmp_path,
        db,
        "v1",
        [{"repo": "o/r", "number": 1, "title": "c0", "verdict": "tp"}],
        name="good.jsonl",
    )
    assert store.ingest_adjudications(good, "v1", db) == 1
    assert store.adjudication_summary(db, "v1")["tp"] == 1


def test_adjudication_rejects_bad_verdict(tmp_path):
    db = tmp_path / "scores.db"
    store.ingest(_write(tmp_path, [
        _rec("o/r", 1, comments=2, matched=1, gt=5, matched_gt=1)]), "v1", db)
    v = _write_verdicts(
        tmp_path,
        db,
        "v1",
        [{"repo": "o/r", "number": 1, "title": "c0", "verdict": "maybe"}],
        name="bad.jsonl",
    )
    try:
        store.ingest_adjudications(v, "v1", db)
    except ValueError as e:
        assert "tp|hedge|noise" in str(e)
    else:
        raise AssertionError("bad verdict must be rejected")


def test_cli_adjudications(tmp_path, capsys):
    db = tmp_path / "scores.db"
    store.ingest(_write(tmp_path, [
        _rec("o/r", 1, comments=2, matched=1, gt=5, matched_gt=1)]), "v1", db)
    v = _write_verdicts(
        tmp_path,
        db,
        "v1",
        [
            {"repo": "o/r", "number": 1, "title": "c0", "verdict": "tp"},
            {"repo": "o/r", "number": 1, "title": "c1", "verdict": "noise"},
        ],
    )
    assert store.main(["--db", str(db), "ingest-adjudications", str(v),
                       "--version", "v1"]) == 0
    capsys.readouterr()
    assert store.main(["--db", str(db), "adjudications", "--version", "v1"]) == 0
    out = capsys.readouterr().out
    assert "2 verdicts" in out and "noise" in out and "50.0%" in out


def _gates_fixture(tmp_path, weak_e=30, weak_m=2, strong_e=10, strong_m=9):
    """A DB + sets dir with controllable weak/strong numbers."""
    db = tmp_path / "scores.db"
    sets = tmp_path / "sets"
    sets.mkdir()
    weak_entries = [
        {"repo": "w/lib", "number": i + 1, "stratum": "A-confident-wrong",
         "reason": "test"} for i in range(40)]
    weak_entries += [
        {"repo": "w/lib", "number": 100 + i, "stratum": "B-silent-where-humans-rich",
         "reason": "test"} for i in range(60)]
    (sets / "weak.jsonl").write_text(
        "".join(json.dumps(e) + "\n" for e in weak_entries))
    (sets / "strong.jsonl").write_text("".join(json.dumps(
        {"repo": "s/lib", "number": i + 1, "reason": "test"}) + "\n"
        for i in range(100)))
    recs = []
    for i in range(40):
        recs.append(_rec("w/lib", i + 1, comments=weak_e, matched=weak_m,
                         gt=5, matched_gt=weak_m))
    for i in range(60):
        recs.append(_rec("w/lib", 100 + i, comments=0, matched=0,
                         gt=8, matched_gt=0))
    for i in range(100):
        recs.append(_rec("s/lib", i + 1, comments=strong_e, matched=strong_m,
                         gt=max(6, strong_m), matched_gt=strong_m))
    store.ingest(_write(tmp_path, recs), "v1", db)
    _audit_all_matches(tmp_path, db, "v1")
    return db, sets


def _audit_all_matches(tmp_path, db, version):
    conn = store.connect(db)
    try:
        rows = conn.execute(
            """SELECT e.repo, e.number, p.record_fingerprint, e.comment_index,
                      e.matched_issue_id, p.repo_base_sha, p.repo_head_sha
               FROM engine_comments e JOIN prs p
                 ON p.version = e.version AND p.repo = e.repo AND p.number = e.number
               WHERE e.version = ? AND e.matched = 1""",
            (version,),
        ).fetchall()
    finally:
        conn.close()
    verdicts = [
        {
            "repo": repo,
            "number": number,
            "record_fingerprint": fingerprint,
            "comment_index": index,
            "issue_id": issue_id,
            "repo_base_sha": base_sha,
            "repo_head_sha": head_sha,
            "verdict": "same",
            "evidence": "Fixture pair refers to the same labeled issue.",
        }
        for repo, number, fingerprint, index, issue_id, base_sha, head_sha in rows
    ]
    path = _write(tmp_path, verdicts, name=f"{version}-match-audit.jsonl")
    return store.ingest_match_adjudications(path, version, db)


def test_gates_pass_scenario(tmp_path):
    db, sets = _gates_fixture(tmp_path, weak_e=30, weak_m=2,
                              strong_e=10, strong_m=9)
    # weak: 1200 posted (40 A x 30), 80 matched -> volume floor passes
    # strong: 900/1000 = 0.9 -> regression guard passes
    # verdicts: 1120 tp on the 1120 unmatched comments (c2..c29 —
    # c0,c1 are matched, and the scoped rates must not see them)
    v = _write_verdicts(
        tmp_path,
        db,
        "v1",
        [
            {"repo": "w/lib", "number": i + 1, "title": f"c{j}", "verdict": "tp"}
            for i in range(40)
            for j in range(2, 30)
        ],
    )
    store.ingest_adjudications(v, "v1", db)
    g = store.gates(db, "v1", sets)
    assert g["weak_posted"] == 1200 and g["weak_matched"] == 80
    assert g["weaka_prs_posting"] == 40
    assert g["strong_precision"] == 0.9
    rows = {r["gate"]: r for r in g["rows"]}
    assert rows["strong-set precision >= 0.809"]["pass"] is True
    assert rows["weak-set comments >= 60"]["pass"] is True
    assert rows["weak-A PRs posting >= 25"]["pass"] is True
    # 1120 unmatched, 1120 tp verdicts -> noise 0, tp_rate 1
    assert rows["noise <= live bar (implied by gate 2)"]["pass"] is True
    assert rows["true precision >= 0.85"]["pass"] is True


def test_gates_unevaluable_without_verdicts(tmp_path):
    db, sets = _gates_fixture(tmp_path)
    g = store.gates(db, "v1", sets)
    rows = {r["gate"]: r for r in g["rows"]}
    assert rows["noise <= live bar (implied by gate 2)"]["pass"] is None
    assert rows["true precision >= 0.85"]["pass"] is None
    # the volume/regression gates still evaluate
    assert rows["strong-set precision >= 0.809"]["pass"] is True


def test_gates_do_not_credit_matcher_positives_without_pair_audit(tmp_path):
    db = tmp_path / "scores.db"
    sets = tmp_path / "sets"
    sets.mkdir()
    (sets / "weak.jsonl").write_text(
        json.dumps({"repo": "w/lib", "number": 1, "stratum": "A"}) + "\n"
    )
    (sets / "strong.jsonl").write_text(
        json.dumps({"repo": "s/lib", "number": 1}) + "\n"
    )
    records = [
        _rec("w/lib", 1, comments=2, matched=1, gt=2, matched_gt=1),
        _rec("s/lib", 1, comments=1, matched=1, gt=2, matched_gt=1),
    ]
    store.ingest(_write(tmp_path, records), "v1", db)
    verdicts = _write_verdicts(
        tmp_path,
        db,
        "v1",
        [{"repo": "w/lib", "number": 1, "title": "c1", "verdict": "tp"}],
    )
    store.ingest_adjudications(verdicts, "v1", db)

    gates = store.gates(db, "v1", sets)
    rows = {row["gate"]: row for row in gates["rows"]}

    assert gates["matched_audit_complete"] is False
    assert gates["strong_precision"] is None
    assert rows["true precision >= 0.85"]["pass"] is None


def test_gates_noise_bar_is_live_derived(tmp_path):
    """Gate 1's bar is gate 2's requirement on this run's own
    matched/posted mix, not a hardcoded constant. A hardcoded 0.1611
    (derived at the baseline's 102/7 mix) contradicts gate 2 at other
    mixes: here posted=60/matched=15, gate 2's bar admits noise up to
    20%, and the hardcoded bar would fail this run gate 2 accepts."""
    db = tmp_path / "scores.db"
    sets = tmp_path / "sets"
    sets.mkdir()
    (sets / "weak.jsonl").write_text("".join(json.dumps(
        {"repo": "w/lib", "number": i + 1, "stratum": "A"}) + "\n"
        for i in range(20)))
    (sets / "strong.jsonl").write_text("")
    # 20 PRs x 3 comments = 60 posted; 15 matched -> 45 unmatched
    recs = [_rec("w/lib", i + 1, comments=3,
                 matched=1 if i < 15 else 0, gt=5,
                 matched_gt=1 if i < 15 else 0) for i in range(20)]
    store.ingest(_write(tmp_path, recs), "v1", db)
    _audit_all_matches(tmp_path, db, "v1")
    # 37 tp + 8 noise over the 45 unmatched comments
    unmatched_titles = [(i + 1, f"c{j}") for i in range(20)
                        for j in range(1 if i < 15 else 0, 3)]
    v = _write_verdicts(
        tmp_path,
        db,
        "v1",
        [
            {
                "repo": "w/lib",
                "number": n,
                "title": t,
                "verdict": "tp" if k < 37 else "noise",
            }
            for k, (n, t) in enumerate(unmatched_titles)
        ],
    )
    store.ingest_adjudications(v, "v1", db)
    g = store.gates(db, "v1", sets)
    rows = {r["gate"]: r for r in g["rows"]}
    assert rows["true precision >= 0.85"]["pass"] is True
    noise_row = rows["noise <= live bar (implied by gate 2)"]
    assert abs(noise_row["measured"] - 8 / 45) < 1e-9
    assert abs(noise_row["threshold"] - 0.2) < 1e-9
    assert noise_row["pass"] is True
    # the hardcoded baseline bar would have failed this run
    assert 8 / 45 > 1 - (0.85 * 102 - 7) / 95


def test_gates_strong_not_ingested_is_na(tmp_path):
    """A mid-protocol check (only the weak run ingested under the
    version) must report n/a, not a measured 0.000 — the strong-set
    gate must not claim a regression that was never measured."""
    db = tmp_path / "scores.db"
    sets = tmp_path / "sets"
    sets.mkdir()
    (sets / "weak.jsonl").write_text("".join(json.dumps(
        {"repo": "w/lib", "number": i + 1, "stratum": "A"}) + "\n"
        for i in range(20)))
    (sets / "strong.jsonl").write_text("".join(json.dumps(
        {"repo": "s/lib", "number": i + 1}) + "\n" for i in range(100)))
    recs = [_rec("w/lib", i + 1, comments=3, matched=1, gt=5, matched_gt=1)
            for i in range(20)]
    store.ingest(_write(tmp_path, recs), "v1", db)
    g = store.gates(db, "v1", sets)
    rows = {r["gate"]: r for r in g["rows"]}
    assert g["strong_posted"] == 0
    assert rows["strong-set precision >= 0.809"]["measured"] is None
    assert rows["strong-set precision >= 0.809"]["pass"] is None


def test_gates_strong_precision_is_na_for_partial_strong_coverage(tmp_path, capsys):
    db = tmp_path / "scores.db"
    sets = tmp_path / "sets"
    sets.mkdir()
    (sets / "weak.jsonl").write_text("")
    (sets / "strong.jsonl").write_text(
        "".join(
            json.dumps({"repo": "s/lib", "number": number}) + "\n" for number in (1, 2)
        )
    )
    store.ingest(
        _write(
            tmp_path, [_rec("s/lib", 1, comments=10, matched=9, gt=9, matched_gt=9)]
        ),
        "v1",
        db,
    )

    gates = store.gates(db, "v1", sets)
    strong_gate = next(
        row for row in gates["rows"] if row["gate"].startswith("strong-set")
    )

    assert gates["strong_precision"] is None
    assert strong_gate["measured"] is None
    assert strong_gate["pass"] is None
    assert gates["strong_scored"] == 1
    assert gates["strong_total"] == 2

    assert (
        store.main(["--db", str(db), "gates", "--version", "v1", "--sets", str(sets)])
        == 1
    )
    assert (
        "strong: 10 posted; precision n/a (matched-pair audit 0/9)" in capsys.readouterr().out
    )


def test_gates_exact_boundary_no_false_fail(tmp_path):
    """Gate 2's float form lands one ulp low at exact boundaries —
    posted=300, matched=11, tp=244 of 289 is exactly 0.85 but computes
    0.8499999999999999 — so the pass checks use exact integer
    arithmetic. Gate 1 sits exactly on its bar in the same mix."""
    db = tmp_path / "scores.db"
    sets = tmp_path / "sets"
    sets.mkdir()
    (sets / "weak.jsonl").write_text("".join(json.dumps(
        {"repo": "w/lib", "number": i + 1, "stratum": "A"}) + "\n"
        for i in range(30)))
    (sets / "strong.jsonl").write_text("")
    # 30 PRs x 10 comments = 300 posted; 11 matched (one each on the
    # first 11 PRs) -> 289 unmatched
    recs = [_rec("w/lib", i + 1, comments=10,
                 matched=1 if i < 11 else 0, gt=10,
                 matched_gt=1 if i < 11 else 0) for i in range(30)]
    store.ingest(_write(tmp_path, recs), "v1", db)
    _audit_all_matches(tmp_path, db, "v1")
    # 244 tp + 45 noise over the 289 unmatched comments: exactly at
    # both bars — (11+244)/300 = 0.85 and noise = the implied ceiling
    unmatched_titles = [(i + 1, f"c{j}") for i in range(30)
                        for j in range(1 if i < 11 else 0, 10)]
    assert len(unmatched_titles) == 289
    v = _write_verdicts(
        tmp_path,
        db,
        "v1",
        [
            {
                "repo": "w/lib",
                "number": n,
                "title": t,
                "verdict": "tp" if k < 244 else "noise",
            }
            for k, (n, t) in enumerate(unmatched_titles)
        ],
    )
    store.ingest_adjudications(v, "v1", db)
    g = store.gates(db, "v1", sets)
    rows = {r["gate"]: r for r in g["rows"]}
    tp_row = rows["true precision >= 0.85"]
    assert tp_row["pass"] is True
    assert tp_row["measured"] == 0.85
    noise_row = rows["noise <= live bar (implied by gate 2)"]
    assert noise_row["pass"] is True
    assert abs(noise_row["measured"] - 45 / 289) < 1e-9
    assert abs(noise_row["threshold"] - 45 / 289) < 1e-9


def test_gates_verdicts_scoped_to_weak_unmatched(tmp_path):
    """A verdict on a matched comment or a strong-set comment passes
    the referential check (those comments exist) but is not the
    protocol's population — it must not move the gate rates."""
    db = tmp_path / "scores.db"
    sets = tmp_path / "sets"
    sets.mkdir()
    (sets / "weak.jsonl").write_text("".join(json.dumps(
        {"repo": "w/lib", "number": i + 1, "stratum": "A"}) + "\n"
        for i in range(20)))
    (sets / "strong.jsonl").write_text("".join(json.dumps(
        {"repo": "s/lib", "number": i + 1}) + "\n" for i in range(100)))
    recs = ([_rec("w/lib", i + 1, comments=3,
                  matched=1 if i < 15 else 0, gt=5,
                  matched_gt=1 if i < 15 else 0) for i in range(20)]
            + [_rec("s/lib", i + 1, comments=10, matched=9, gt=9, matched_gt=9)
               for i in range(100)])
    store.ingest(_write(tmp_path, recs), "v1", db)
    _audit_all_matches(tmp_path, db, "v1")
    unmatched_titles = [(i + 1, f"c{j}") for i in range(20)
                        for j in range(1 if i < 15 else 0, 3)]
    # strays: one verdict on a MATCHED weak comment, one on a
    # strong-set comment — both accepted by the referential check
    verdict_rows = [
        {
            "repo": "w/lib",
            "number": n,
            "title": t,
            "verdict": "tp" if k < 37 else "noise",
        }
        for k, (n, t) in enumerate(unmatched_titles)
    ]
    verdict_rows.extend(
        [
            {"repo": "w/lib", "number": 1, "title": "c0", "verdict": "noise"},
            {"repo": "s/lib", "number": 1, "title": "c0", "verdict": "noise"},
        ]
    )
    v = _write_verdicts(tmp_path, db, "v1", verdict_rows)
    store.ingest_adjudications(v, "v1", db)
    g = store.gates(db, "v1", sets)
    rows = {r["gate"]: r for r in g["rows"]}
    assert g["adjudicated"] == 45  # strays excluded from the gate rates
    assert abs(rows["noise <= live bar (implied by gate 2)"]["measured"]
               - 8 / 45) < 1e-9
    assert rows["true precision >= 0.85"]["pass"] is True
    assert store.adjudication_summary(db, "v1")["total"] == 47  # raw view


def test_gates_partial_adjudication_is_na(tmp_path):
    """Gates 1-2 extrapolate tp_rate over ALL unmatched comments —
    adjudicating only part of them would manufacture a pass from a
    sample, so they report n/a until coverage is complete."""
    db = tmp_path / "scores.db"
    sets = tmp_path / "sets"
    sets.mkdir()
    (sets / "weak.jsonl").write_text("".join(json.dumps(
        {"repo": "w/lib", "number": i + 1, "stratum": "A"}) + "\n"
        for i in range(20)))
    (sets / "strong.jsonl").write_text("")
    recs = [_rec("w/lib", i + 1, comments=3,
                 matched=1 if i < 15 else 0, gt=5,
                 matched_gt=1 if i < 15 else 0) for i in range(20)]
    store.ingest(_write(tmp_path, recs), "v1", db)
    unmatched_titles = [(i + 1, f"c{j}") for i in range(20)
                        for j in range(1 if i < 15 else 0, 3)]
    v = _write_verdicts(
        tmp_path,
        db,
        "v1",
        [
            {"repo": "w/lib", "number": n, "title": t, "verdict": "tp"}
            for n, t in unmatched_titles[:20]
        ],  # 20 of 45 — all tp
    )
    store.ingest_adjudications(v, "v1", db)
    g = store.gates(db, "v1", sets)
    rows = {r["gate"]: r for r in g["rows"]}
    assert g["adjudicated"] == 20
    assert rows["noise <= live bar (implied by gate 2)"]["pass"] is None
    assert rows["true precision >= 0.85"]["pass"] is None


def test_gates_reports_weak_set_recall(tmp_path):
    """The interim weak-set recall criterion is an explicit, set-scoped gate.

    Incomplete weak PR coverage or matched-pair audit makes it n/a rather than
    inflating the metric by shrinking the denominator. A non-weak PR with a
    different recall pins the weak-only aggregation boundary.
    """
    db = tmp_path / "scores.db"
    sets = tmp_path / "sets"
    sets.mkdir()
    (sets / "weak.jsonl").write_text("".join(json.dumps(
        {"repo": "w/lib", "number": i + 1, "stratum": "A"}) + "\n"
        for i in range(25)))
    (sets / "strong.jsonl").write_text("")
    # 20 of the 25 weak PRs scored, plus a non-weak PR whose recall is
    # deliberately different — pinning the scoping the old fixture
    # (all-weak rows) left unguarded
    recs = [_rec("w/lib", i + 1, comments=3, matched=2, gt=5, matched_gt=2)
            for i in range(20)]
    recs.append(_rec("s/lib", 1, comments=2, matched=1, gt=5, matched_gt=1))
    store.ingest(_write(tmp_path, recs), "v1", db)
    _audit_all_matches(tmp_path, db, "v1")
    g = store.gates(db, "v1", sets)
    assert g["weak_scored"] == 20 and g["weak_total"] == 25
    assert g["weak_recall"] is None    # incomplete run — n/a, not inflated
    # score the missing 5: complete run, and s/lib's 4/5 must not leak
    # into the weak-set figure
    recs += [_rec("w/lib", i + 1, comments=3, matched=2, gt=5, matched_gt=2)
             for i in range(20, 25)]
    store.ingest(_write(tmp_path, recs, name="run2.jsonl"), "v1", db)
    _audit_all_matches(tmp_path, db, "v1")
    g = store.gates(db, "v1", sets)
    assert g["weak_recall"] == 50 / 125  # 25 PRs x (2 of 5), weak set only
    recall_gate = next(
        row for row in g["rows"] if row["gate"].startswith("weak-set recall")
    )
    assert recall_gate["threshold"] == 0.02
    assert recall_gate["pass"] is True


def test_gates_cli_recall_na_on_partial_run(tmp_path, capsys):
    """The header's n/a branch names the gap, so a split run reads as
    incomplete rather than as a (inflated) measured recall."""
    db = tmp_path / "scores.db"
    sets = tmp_path / "sets"
    sets.mkdir()
    (sets / "weak.jsonl").write_text("".join(json.dumps(
        {"repo": "w/lib", "number": i + 1, "stratum": "A" if i == 0 else "B"})
        + "\n" for i in range(2)))
    (sets / "strong.jsonl").write_text("")
    # only PR 1 scored — PR 2 (stratum B) missing from the run
    store.ingest(_write(tmp_path, [
        _rec("w/lib", 1, comments=1, matched=0, gt=2, matched_gt=0)]),
        "v1", db)
    rc = store.main(["--db", str(db), "gates", "--version", "v1",
                     "--sets", str(sets)])
    out = capsys.readouterr().out
    assert rc == 1
    assert "weak-set recall: n/a (1/2 weak PRs scored)" in out


def test_duplicate_verdict_rejected(tmp_path):
    """A file carrying two verdicts for the same comment — even with
    different verdicts — is one comment judged twice. The table PK
    would catch it as a raw IntegrityError; the trust boundary
    reports its own violations uniformly instead, and stores nothing."""
    db = tmp_path / "scores.db"
    store.ingest(_write(tmp_path, [_titled_rec(["c0", "c1"])], "run.jsonl"),
                 "v1", db)
    v = _write_verdicts(
        tmp_path,
        db,
        "v1",
        [
            {"repo": "o/r", "number": 1, "title": "c0", "verdict": "tp"},
            {"repo": "o/r", "number": 1, "title": "c0", "verdict": "noise"},
        ],
    )
    with pytest.raises(ValueError, match="judged once"):
        store.ingest_adjudications(v, "v1", db)
    assert store.adjudication_summary(db, "v1") == {}  # nothing stored


def test_gates_strong_regression_detected(tmp_path):
    db, sets = _gates_fixture(tmp_path, strong_e=10, strong_m=5)
    g = store.gates(db, "v1", sets)
    rows = {r["gate"]: r for r in g["rows"]}
    assert rows["strong-set precision >= 0.809"]["pass"] is False
    assert abs(g["strong_precision"] - 0.5) < 1e-9


def test_gates_silence_fails_volume_floor(tmp_path):
    db, sets = _gates_fixture(tmp_path, weak_e=0, weak_m=0)
    g = store.gates(db, "v1", sets)
    rows = {r["gate"]: r for r in g["rows"]}
    assert rows["weak-set comments >= 60"]["pass"] is False
    assert rows["weak-A PRs posting >= 25"]["pass"] is False


def test_cli_gates(tmp_path, capsys):
    db, sets = _gates_fixture(tmp_path, weak_e=30, weak_m=2,
                              strong_e=10, strong_m=9)
    rc = store.main(["--db", str(db), "gates", "--version", "v1",
                     "--sets", str(sets)])
    out = capsys.readouterr().out
    assert rc == 1  # gates 1-2 unevaluable (no verdicts) -> not all pass
    assert "Week 3.5 interim gates for 'v1'" in out and "[ n/a]" in out
    assert "strong: 1000 posted" in out  # strong run ingested, gate 5 live


def test_ingest_rejects_run_bound_row_without_persisted_attempt(tmp_path, monkeypatch):
    spend_db = tmp_path / "missing-spend-ledger.sqlite3"
    monkeypatch.setattr(bench, "DEFAULT_BENCHMARK_SPEND_DB", spend_db)
    record = _rec("o/r", 1, comments=1, matched=1, gt=1, matched_gt=1)
    record["gt_issues"][0]["line"] = 10
    record["benchmark_run"] = {
        "run_tag": "run-v1",
        "scope_sha256": "a" * 64,
        "repo_context": False,
        "ledger_id": "b" * 64,
        "spend_cap_id": "cap-v1",
        "budget_manifest_sha256": "c" * 64,
    }
    record["spend_attestation"] = {
        "attestation_valid": True,
        "job_id": "missing-job",
        "attempt_id": "missing-attempt",
        "experiment_id": "route-v1",
        "spend_cap_id": "cap-v1",
        "spend_ledger_id": "b" * 64,
        "requested_model": "model",
        "served_model": "model",
        "provider": "provider",
        "quantization": "fp16",
        "attempt_state": "settled",
        "limit_usd": "1.00",
        "charged_usd": "0.0001",
        "reserved_usd": "0",
        "attempt_reserved_usd": "0.50",
        "attempt_charged_usd": "0.0001",
        "experiment_spend": {
            "limit_usd": "300.00",
            "charged_usd": "0.0001",
            "reserved_usd": "0",
            "blocked": False,
            "closed": False,
        },
        "price_policy_id": "offline",
        "cost_basis": "offline",
        "prompt_tokens": 1,
        "completion_tokens": 1,
    }
    results = _write(tmp_path, [record], name="run-bound.jsonl")
    db = tmp_path / "scores.db"

    with pytest.raises(ValueError, match="spend ledger|persisted spend"):
        store.ingest(results, "run-v1", db)

    assert not db.exists()


def test_ingest_rejects_empty_benchmark_run_marker(tmp_path):
    record = _rec("o/r", 1, comments=1, matched=1, gt=1, matched_gt=1)
    record["gt_issues"][0]["line"] = 10
    record["benchmark_run"] = {}
    results = _write(tmp_path, [record], name="empty-run-marker.jsonl")

    with pytest.raises(ValueError, match="invalid status=ok score record"):
        store.ingest(results, "empty-marker", tmp_path / "scores.db")
