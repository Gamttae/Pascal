"""TDD for eval.store: versioned SQLite score storage."""
import json

from eval import store


def _rec(repo, number, comments, matched, gt, matched_gt,
         status="ok", model="z-ai/glm-5.3-flash"):
    return {"repo": repo, "number": number, "status": status,
            "model": model, "min_confidence": 0.5, "reasoning": "medium",
            "title": "t",
            "engine_comments": [
                {"path": "a.py", "line": 10, "severity": "blocker",
                 "category": "correctness", "title": f"c{i}",
                 "body": "b", "confidence": 0.8} for i in range(comments)],
            "matched": [{"comment": {"title": f"c{i}"}, "issue_id": f"g{i}"}
                        for i in range(matched)],
            "gt_issues": [
                {"id": f"g{i}", "kind": "line", "severity": "inline",
                 "title": f"h{i}", "description": "d", "files": ["a.py"],
                 "matched": i < matched_gt} for i in range(gt)],
            "metrics": {"engine_comments": comments, "matched": matched,
                        "nits": 0, "gt_issues": gt, "matched_gt": matched_gt,
                        "precision": (matched / comments) if comments else None,
                        "recall": matched_gt / gt if gt else None}}


def _write(tmp_path, recs, name="results.jsonl"):
    p = tmp_path / name
    p.write_text("".join(json.dumps(r) + "\n" for r in recs))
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


def test_ingest_idempotent(tmp_path):
    db = tmp_path / "scores.db"
    p = _write(tmp_path, [_rec("o/r", 1, comments=3, matched=2, gt=5, matched_gt=2)])
    store.ingest(p, "v1", db)
    store.ingest(p, "v1", db)          # re-ingest replaces, not duplicates
    agg = store.aggregate(db, "v1")
    assert agg["records"] == 1 and agg["engine_comments"] == 3
    assert len(store.versions(db)) == 1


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
    assert "precision 0.500" in out and "recall 0.250" in out
    assert "o/r" in out and "blocker" in out
    assert store.main(["--db", str(db), "versions"]) == 0
    assert "v1" in capsys.readouterr().out


def test_adjudication_ingest_and_summary(tmp_path):
    db = tmp_path / "scores.db"
    v = tmp_path / "verdicts.jsonl"
    v.write_text("".join(json.dumps(r) + "\n" for r in [
        {"repo": "o/r", "number": 1, "title": "c0", "verdict": "tp",
         "evidence": "diff line 42"},
        {"repo": "o/r", "number": 1, "title": "c1", "verdict": "hedge",
         "evidence": "unverifiable from diff"},
        {"repo": "o/r", "number": 2, "title": "c0", "verdict": "noise",
         "evidence": "refuted: base source uses compact separators"},
    ]))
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


def test_adjudication_rejects_bad_verdict(tmp_path):
    db = tmp_path / "scores.db"
    v = tmp_path / "bad.jsonl"
    v.write_text(json.dumps(
        {"repo": "o/r", "number": 1, "title": "c0", "verdict": "maybe"}) + "\n")
    try:
        store.ingest_adjudications(v, "v1", db)
    except ValueError as e:
        assert "tp|hedge|noise" in str(e)
    else:
        raise AssertionError("bad verdict must be rejected")


def test_cli_adjudications(tmp_path, capsys):
    db = tmp_path / "scores.db"
    v = tmp_path / "verdicts.jsonl"
    v.write_text("".join(json.dumps(r) + "\n" for r in [
        {"repo": "o/r", "number": 1, "title": "c0", "verdict": "tp"},
        {"repo": "o/r", "number": 1, "title": "c1", "verdict": "noise"},
    ]))
    assert store.main(["--db", str(db), "ingest-adjudications", str(v),
                       "--version", "v1"]) == 0
    capsys.readouterr()
    assert store.main(["--db", str(db), "adjudications", "--version", "v1"]) == 0
    out = capsys.readouterr().out
    assert "2 verdicts" in out and "noise" in out and "50.0%" in out
