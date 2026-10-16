"""TDD for eval.store: versioned SQLite score storage."""
import json

import pytest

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


def _titled_rec(titles, matched=()):
    """A record with explicit engine-comment titles — verdict
    attribution and the scoped gate rates are keyed on them."""
    return {
        "repo": "o/r", "number": 1, "status": "ok", "title": "t",
        "engine_comments": [
            {"path": "a.py", "line": 10, "severity": "blocker",
             "category": "correctness", "title": t, "body": "b",
             "confidence": 0.8} for t in titles],
        "matched": [{"comment": {"title": t}} for t in matched],
        "gt_issues": [
            {"id": f"g{i}", "kind": "line", "severity": "inline",
             "title": f"h{i}", "description": "d", "files": ["a.py"],
             "matched": False} for i in range(4)],
        "metrics": {"engine_comments": len(titles), "matched": len(matched),
                    "nits": 0, "gt_issues": 4, "matched_gt": 0,
                    "precision": 0.0, "recall": 0.0},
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
    v = tmp_path / "verdicts.jsonl"
    v.write_text(json.dumps({"repo": "o/r", "number": 1, "title": "c0",
                             "verdict": "tp"}) + "\n")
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
    v = tmp_path / "verdicts.jsonl"
    v.write_text(json.dumps({"repo": "o/r", "number": 1, "title": "dup",
                             "verdict": "tp"}) + "\n")
    with pytest.raises(ValueError, match="multiple unmatched comments"):
        store.ingest_adjudications(v, "v1", db)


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
    store.ingest(_write(tmp_path, [
        _rec("o/r", 1, comments=2, matched=1, gt=5, matched_gt=1),
        _rec("o/r", 2, comments=1, matched=0, gt=5, matched_gt=0)]), "v1", db)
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


def test_adjudication_reingest_of_smaller_file_removes_rows(tmp_path):
    """Re-ingesting a strictly smaller verdict file must DELETE the
    version's rows, not just upsert: a retracted verdict persisting
    from an earlier file contaminates the noise rate every Week-1 gate
    is denominated in."""
    db = tmp_path / "scores.db"
    store.ingest(_write(tmp_path, [
        _rec("o/r", 1, comments=2, matched=1, gt=5, matched_gt=1)]), "v1", db)
    two = tmp_path / "two.jsonl"
    two.write_text("".join(json.dumps(r) + "\n" for r in [
        {"repo": "o/r", "number": 1, "title": "c0", "verdict": "tp"},
        {"repo": "o/r", "number": 1, "title": "c1", "verdict": "noise"},
    ]))
    one = tmp_path / "one.jsonl"
    one.write_text(json.dumps(
        {"repo": "o/r", "number": 1, "title": "c0", "verdict": "tp"}) + "\n")
    store.ingest_adjudications(two, "v1", db)
    store.ingest_adjudications(one, "v1", db)
    s = store.adjudication_summary(db, "v1")
    assert s["total"] == 1 and s["tp"] == 1 and s["noise"] == 0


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
    good = tmp_path / "good.jsonl"
    good.write_text(json.dumps(
        {"repo": "o/r", "number": 1, "title": "c0", "verdict": "tp"}) + "\n")
    assert store.ingest_adjudications(good, "v1", db) == 1
    assert store.adjudication_summary(db, "v1")["tp"] == 1


def test_adjudication_rejects_bad_verdict(tmp_path):
    db = tmp_path / "scores.db"
    store.ingest(_write(tmp_path, [
        _rec("o/r", 1, comments=2, matched=1, gt=5, matched_gt=1)]), "v1", db)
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
    store.ingest(_write(tmp_path, [
        _rec("o/r", 1, comments=2, matched=1, gt=5, matched_gt=1)]), "v1", db)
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


def _gates_fixture(tmp_path, weak_e=30, weak_m=2, strong_e=10, strong_m=9):
    """A DB + sets dir with controllable weak/strong numbers."""
    db = tmp_path / "scores.db"
    sets = tmp_path / "sets"
    sets.mkdir()
    weak_entries = [
        {"repo": "w/lib", "number": i, "stratum": "A-confident-wrong",
         "reason": "test"} for i in range(40)]
    weak_entries += [
        {"repo": "w/lib", "number": 100 + i, "stratum": "B-silent-where-humans-rich",
         "reason": "test"} for i in range(60)]
    (sets / "weak.jsonl").write_text(
        "".join(json.dumps(e) + "\n" for e in weak_entries))
    (sets / "strong.jsonl").write_text("".join(json.dumps(
        {"repo": "s/lib", "number": i, "reason": "test"}) + "\n"
        for i in range(100)))
    recs = []
    for i in range(40):
        recs.append(_rec("w/lib", i, comments=weak_e, matched=weak_m,
                         gt=5, matched_gt=weak_m))
    for i in range(60):
        recs.append(_rec("w/lib", 100 + i, comments=0, matched=0,
                         gt=8, matched_gt=0))
    for i in range(100):
        recs.append(_rec("s/lib", i, comments=strong_e, matched=strong_m,
                         gt=6, matched_gt=strong_m))
    store.ingest(_write(tmp_path, recs), "v1", db)
    return db, sets


def test_gates_pass_scenario(tmp_path):
    db, sets = _gates_fixture(tmp_path, weak_e=30, weak_m=2,
                              strong_e=10, strong_m=9)
    # weak: 1200 posted (40 A x 30), 80 matched -> volume floor passes
    # strong: 900/1000 = 0.9 -> regression guard passes
    # verdicts: 1120 tp on the 1120 unmatched comments (c2..c29 —
    # c0,c1 are matched, and the scoped rates must not see them)
    v = tmp_path / "verdicts.jsonl"
    v.write_text("".join(json.dumps(
        {"repo": "w/lib", "number": i, "title": f"c{j}", "verdict": "tp"})
        + "\n" for i in range(40) for j in range(2, 30)))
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
        {"repo": "w/lib", "number": i, "stratum": "A"}) + "\n"
        for i in range(20)))
    (sets / "strong.jsonl").write_text("")
    # 20 PRs x 3 comments = 60 posted; 15 matched -> 45 unmatched
    recs = [_rec("w/lib", i, comments=3,
                 matched=1 if i < 15 else 0, gt=5,
                 matched_gt=1 if i < 15 else 0) for i in range(20)]
    store.ingest(_write(tmp_path, recs), "v1", db)
    # 37 tp + 8 noise over the 45 unmatched comments
    unmatched_titles = [(i, f"c{j}") for i in range(20)
                        for j in range(1 if i < 15 else 0, 3)]
    v = tmp_path / "verdicts.jsonl"
    v.write_text("".join(json.dumps(
        {"repo": "w/lib", "number": n, "title": t,
         "verdict": "tp" if k < 37 else "noise"}) + "\n"
        for k, (n, t) in enumerate(unmatched_titles)))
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
        {"repo": "w/lib", "number": i, "stratum": "A"}) + "\n"
        for i in range(20)))
    (sets / "strong.jsonl").write_text("".join(json.dumps(
        {"repo": "s/lib", "number": i}) + "\n" for i in range(100)))
    recs = [_rec("w/lib", i, comments=3, matched=1, gt=5, matched_gt=1)
            for i in range(20)]
    store.ingest(_write(tmp_path, recs), "v1", db)
    g = store.gates(db, "v1", sets)
    rows = {r["gate"]: r for r in g["rows"]}
    assert g["strong_posted"] == 0
    assert rows["strong-set precision >= 0.809"]["measured"] is None
    assert rows["strong-set precision >= 0.809"]["pass"] is None


def test_gates_exact_boundary_no_false_fail(tmp_path):
    """Gate 2's float form lands one ulp low at exact boundaries —
    posted=300, matched=11, tp=244 of 289 is exactly 0.85 but computes
    0.8499999999999999 — so the pass checks use exact integer
    arithmetic. Gate 1 sits exactly on its bar in the same mix."""
    db = tmp_path / "scores.db"
    sets = tmp_path / "sets"
    sets.mkdir()
    (sets / "weak.jsonl").write_text("".join(json.dumps(
        {"repo": "w/lib", "number": i, "stratum": "A"}) + "\n"
        for i in range(30)))
    (sets / "strong.jsonl").write_text("")
    # 30 PRs x 10 comments = 300 posted; 11 matched (one each on the
    # first 11 PRs) -> 289 unmatched
    recs = [_rec("w/lib", i, comments=10,
                 matched=1 if i < 11 else 0, gt=10,
                 matched_gt=1 if i < 11 else 0) for i in range(30)]
    store.ingest(_write(tmp_path, recs), "v1", db)
    # 244 tp + 45 noise over the 289 unmatched comments: exactly at
    # both bars — (11+244)/300 = 0.85 and noise = the implied ceiling
    unmatched_titles = [(i, f"c{j}") for i in range(30)
                        for j in range(1 if i < 11 else 0, 10)]
    assert len(unmatched_titles) == 289
    v = tmp_path / "verdicts.jsonl"
    v.write_text("".join(json.dumps(
        {"repo": "w/lib", "number": n, "title": t,
         "verdict": "tp" if k < 244 else "noise"}) + "\n"
        for k, (n, t) in enumerate(unmatched_titles)))
    store.ingest_adjudications(v, "v1", db)
    g = store.gates(db, "v1", sets)
    rows = {r["gate"]: r for r in g["rows"]}
    tp_row = rows["true precision >= 0.85"]
    assert tp_row["pass"] is True
    assert tp_row["measured"] < 0.85  # the float trap this guards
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
        {"repo": "w/lib", "number": i, "stratum": "A"}) + "\n"
        for i in range(20)))
    (sets / "strong.jsonl").write_text("".join(json.dumps(
        {"repo": "s/lib", "number": i}) + "\n" for i in range(100)))
    recs = ([_rec("w/lib", i, comments=3,
                  matched=1 if i < 15 else 0, gt=5,
                  matched_gt=1 if i < 15 else 0) for i in range(20)]
            + [_rec("s/lib", i, comments=10, matched=9, gt=6, matched_gt=9)
               for i in range(100)])
    store.ingest(_write(tmp_path, recs), "v1", db)
    unmatched_titles = [(i, f"c{j}") for i in range(20)
                        for j in range(1 if i < 15 else 0, 3)]
    v = tmp_path / "verdicts.jsonl"
    v.write_text("".join(json.dumps(
        {"repo": "w/lib", "number": n, "title": t,
         "verdict": "tp" if k < 37 else "noise"}) + "\n"
        for k, (n, t) in enumerate(unmatched_titles)))
    # strays: one verdict on a MATCHED weak comment, one on a
    # strong-set comment — both accepted by the referential check
    v.write_text(v.read_text() + json.dumps(
        {"repo": "w/lib", "number": 0, "title": "c0",
         "verdict": "noise"}) + "\n" + json.dumps(
        {"repo": "s/lib", "number": 0, "title": "c0",
         "verdict": "noise"}) + "\n")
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
        {"repo": "w/lib", "number": i, "stratum": "A"}) + "\n"
        for i in range(20)))
    (sets / "strong.jsonl").write_text("")
    recs = [_rec("w/lib", i, comments=3,
                 matched=1 if i < 15 else 0, gt=5,
                 matched_gt=1 if i < 15 else 0) for i in range(20)]
    store.ingest(_write(tmp_path, recs), "v1", db)
    unmatched_titles = [(i, f"c{j}") for i in range(20)
                        for j in range(1 if i < 15 else 0, 3)]
    v = tmp_path / "verdicts.jsonl"
    v.write_text("".join(json.dumps(
        {"repo": "w/lib", "number": n, "title": t, "verdict": "tp"}) + "\n"
        for n, t in unmatched_titles[:20]))  # 20 of 45 — all tp
    store.ingest_adjudications(v, "v1", db)
    g = store.gates(db, "v1", sets)
    rows = {r["gate"]: r for r in g["rows"]}
    assert g["adjudicated"] == 20
    assert rows["noise <= live bar (implied by gate 2)"]["pass"] is None
    assert rows["true precision >= 0.85"]["pass"] is None


def test_gates_reports_weak_set_recall(tmp_path):
    """The Week-2 go/no-go's first criterion (weak-set recall >= 0.02)
    is reported in the gates header — set-scoped over eval/sets, so the
    criterion needs no hand arithmetic. Deliberately not a gate row:
    the exit code stays Week-1-only. n/a unless EVERY weak PR has a
    scored record: stratum-B PRs contribute only zeros, so a run
    missing them is indistinguishable in every other gate yet would
    shrink the denominator and inflate the figure across the Week-2
    bar (the round-5 split-run class, unique to this field)."""
    db = tmp_path / "scores.db"
    sets = tmp_path / "sets"
    sets.mkdir()
    (sets / "weak.jsonl").write_text("".join(json.dumps(
        {"repo": "w/lib", "number": i, "stratum": "A"}) + "\n"
        for i in range(25)))
    (sets / "strong.jsonl").write_text("")
    # 20 of the 25 weak PRs scored, plus a non-weak PR whose recall is
    # deliberately different — pinning the scoping the old fixture
    # (all-weak rows) left unguarded
    recs = [_rec("w/lib", i, comments=3, matched=1, gt=5, matched_gt=2)
            for i in range(20)]
    recs.append(_rec("s/lib", 1, comments=2, matched=0, gt=5, matched_gt=4))
    store.ingest(_write(tmp_path, recs), "v1", db)
    g = store.gates(db, "v1", sets)
    assert g["weak_scored"] == 20 and g["weak_total"] == 25
    assert g["weak_recall"] is None    # incomplete run — n/a, not inflated
    # score the missing 5: complete run, and s/lib's 4/5 must not leak
    # into the weak-set figure
    recs += [_rec("w/lib", i, comments=3, matched=1, gt=5, matched_gt=2)
             for i in range(20, 25)]
    store.ingest(_write(tmp_path, recs, name="run2.jsonl"), "v1", db)
    g = store.gates(db, "v1", sets)
    assert g["weak_recall"] == 50 / 125  # 25 PRs x (2 of 5), weak set only


def test_gates_cli_recall_na_on_partial_run(tmp_path, capsys):
    """The header's n/a branch names the gap, so a split run reads as
    incomplete rather than as a (inflated) measured recall."""
    db = tmp_path / "scores.db"
    sets = tmp_path / "sets"
    sets.mkdir()
    (sets / "weak.jsonl").write_text("".join(json.dumps(
        {"repo": "w/lib", "number": i, "stratum": "A" if i == 0 else "B"})
        + "\n" for i in range(2)))
    (sets / "strong.jsonl").write_text("")
    # only PR 0 scored — PR 1 (stratum B) missing from the run
    store.ingest(_write(tmp_path, [
        _rec("w/lib", 0, comments=1, matched=0, gt=2, matched_gt=1)]),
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
    v = tmp_path / "verdicts.jsonl"
    v.write_text(json.dumps({"repo": "o/r", "number": 1, "title": "c0",
                             "verdict": "tp"}) + "\n"
                 + json.dumps({"repo": "o/r", "number": 1, "title": "c0",
                               "verdict": "noise"}) + "\n")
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
    assert "gates for 'v1'" in out and "[ n/a]" in out
    assert "strong: 1000 posted" in out  # strong run ingested, gate 5 live
