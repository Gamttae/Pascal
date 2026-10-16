"""SQLite store for benchmark scores — the long-term home for results.

JSONL results files are append-only run artifacts: fine for one run,
painful once there are many versions to compare. This module loads any
results JSONL into `data/scores.db` under a *version* label (e.g.
`original`, `rescored`, `v5-prompt`), then answers the aggregate
questions with SQL instead of ad-hoc scripts:

- `ingest` — load a results file under a version (idempotent: re-running
  replaces ALL that version's rows — scores, comments, ground truth and
  the verdicts bound to them)
- `report` — headline aggregate, per-repo, per-model, per-severity
  breakdowns for a version
- `versions` — list what's stored

Schema (one row per PR per version, plus the comment-level rows that
make severity/category slicing possible):

    scoring_versions(version, source, ingested_at, records)
    prs(version, repo, number, status, model, min_confidence, reasoning,
        title, engine_comments, matched, nits, gt_issues, matched_gt,
        precision, recall)
    engine_comments(version, repo, number, path, line, severity,
        category, title, body, confidence, matched)
    gt_issues(version, repo, number, id, kind, severity, title,
        description, files, matched)
    adjudications(version, repo, number, comment_title, verdict, evidence)

`ingest` loads results JSONL; `ingest_adjudications` loads verdict
JSONL ({repo, number, title, verdict, evidence}) so the blind
re-adjudication protocol's output lives next to the scores it
qualifies; `adjudication_summary` turns those verdicts into the
noise/hedge/TP rates the gap plan's gates are denominated in (the
gates scope them to the weak set's unmatched comments via
`weak_keys`).

    unset PYTHONPATH
    .venv/bin/python -m eval.store ingest data/results-rescored.jsonl --version rescored
    .venv/bin/python -m eval.store ingest-adjudications verdicts.jsonl --version rescored
    .venv/bin/python -m eval.store adjudications --version rescored
    .venv/bin/python -m eval.store gates --version <tag> --sets eval/sets
    .venv/bin/python -m eval.store report --version rescored
    .venv/bin/python -m eval.store versions
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_DB = Path("data/scores.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS scoring_versions (
    version     TEXT PRIMARY KEY,
    source      TEXT NOT NULL,
    ingested_at TEXT NOT NULL,
    records     INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS prs (
    version         TEXT NOT NULL,
    repo            TEXT NOT NULL,
    number          INTEGER NOT NULL,
    status          TEXT NOT NULL,
    model           TEXT,
    min_confidence  REAL,
    reasoning       TEXT,
    title           TEXT,
    engine_comments INTEGER,
    matched         INTEGER,
    nits            INTEGER,
    gt_issues       INTEGER,
    matched_gt      INTEGER,
    precision       REAL,
    recall          REAL,
    PRIMARY KEY (version, repo, number)
);
CREATE TABLE IF NOT EXISTS engine_comments (
    version    TEXT NOT NULL,
    repo       TEXT NOT NULL,
    number     INTEGER NOT NULL,
    path       TEXT,
    line       INTEGER,
    severity   TEXT,
    category   TEXT,
    title      TEXT,
    body       TEXT,
    confidence REAL,
    matched    INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS gt_issues (
    version     TEXT NOT NULL,
    repo        TEXT NOT NULL,
    number      INTEGER NOT NULL,
    id          TEXT NOT NULL,
    kind        TEXT,
    severity    TEXT,
    title       TEXT,
    description TEXT,
    files       TEXT,
    matched     INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS adjudications (
    version       TEXT NOT NULL,
    repo          TEXT NOT NULL,
    number        INTEGER NOT NULL,
    comment_title TEXT NOT NULL,
    verdict       TEXT NOT NULL,   -- tp | hedge | noise
    evidence      TEXT,
    PRIMARY KEY (version, repo, number, comment_title)
);
CREATE INDEX IF NOT EXISTS idx_prs_version ON prs(version);
CREATE INDEX IF NOT EXISTS idx_comments_version ON engine_comments(version, severity);
CREATE INDEX IF NOT EXISTS idx_gt_version ON gt_issues(version, severity);
CREATE INDEX IF NOT EXISTS idx_adjudications_version ON adjudications(version);
"""


def connect(db_path: str | Path = DEFAULT_DB) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.executescript(SCHEMA)
    return conn


def ingest(results_path: str | Path, version: str,
           db_path: str | Path = DEFAULT_DB) -> int:
    """Load a results JSONL under `version`; returns the record count.

    Idempotent: the version's rows — scores, comments, ground truth
    and the blind re-adjudication verdicts bound to them — are deleted
    and re-inserted inside one transaction, so a re-ingest after a
    scoring fix replaces the stale numbers instead of duplicating
    them. Verdicts cascade because they are keyed to the run's
    comment population: keeping them across a re-ingest would score
    the new run with verdicts for comments it no longer posts (the
    unscoped `adjudications` view would report a phantom 100% tp).
    """
    recs = [json.loads(line) for line in Path(results_path).read_text().splitlines()
            if line.strip()]
    conn = connect(db_path)
    try:
        with conn:  # transaction: delete + insert are atomic
            conn.execute("DELETE FROM prs WHERE version = ?", (version,))
            conn.execute("DELETE FROM engine_comments WHERE version = ?", (version,))
            conn.execute("DELETE FROM gt_issues WHERE version = ?", (version,))
            conn.execute("DELETE FROM adjudications WHERE version = ?", (version,))
            for r in recs:
                repo, number = r["repo"], r["number"]
                m = r.get("metrics") or {}
                conn.execute(
                    "INSERT INTO prs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (version, repo, number, r.get("status", "?"),
                     r.get("model"), r.get("min_confidence"),
                     r.get("reasoning"), r.get("title"),
                     m.get("engine_comments"), m.get("matched"),
                     m.get("nits"), m.get("gt_issues"),
                     m.get("matched_gt"), m.get("precision"),
                     m.get("recall")))
                matched_titles = {mc["comment"]["title"]
                                  for mc in r.get("matched", [])}
                for c in r.get("engine_comments", []):
                    conn.execute(
                        "INSERT INTO engine_comments VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (version, repo, number, c.get("path"), c.get("line"),
                         c.get("severity"), c.get("category"), c.get("title"),
                         c.get("body"), c.get("confidence"),
                         int(c.get("title") in matched_titles)))
                for i in r.get("gt_issues", []):
                    conn.execute(
                        "INSERT INTO gt_issues VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (version, repo, number, i.get("id"), i.get("kind"),
                         i.get("severity"), i.get("title"),
                         i.get("description"),
                         json.dumps(sorted(i.get("files", []))),
                         int(bool(i.get("matched")))))
            conn.execute(
                "INSERT OR REPLACE INTO scoring_versions VALUES (?,?,?,?)",
                (version, str(results_path),
                 datetime.now(timezone.utc).isoformat(timespec="seconds"),
                 len(recs)))
    finally:
        conn.close()
    return len(recs)


def aggregate(db_path: str | Path, version: str) -> dict:
    """Headline numbers for a version — the SQL twin of
    `eval.benchmark --aggregate`."""
    conn = connect(db_path)
    try:
        row = conn.execute(
            """SELECT COUNT(*),
                      SUM(status = 'ok'),
                      SUM(status = 'error'),
                      SUM(status = 'no-ground-truth'),
                      SUM(CASE WHEN status = 'ok' THEN engine_comments END),
                      SUM(CASE WHEN status = 'ok' THEN matched END),
                      SUM(CASE WHEN status = 'ok' THEN gt_issues END),
                      SUM(CASE WHEN status = 'ok' THEN matched_gt END),
                      COUNT(DISTINCT CASE WHEN status = 'ok' THEN repo END)
               FROM prs WHERE version = ?""", (version,)).fetchone()
        (records, ok, errs, nogt, comments, matched, gt, matched_gt,
         repos) = row
        zero = conn.execute(
            """SELECT COUNT(*) FROM prs
               WHERE version = ? AND status = 'ok'
                 AND engine_comments = 0""", (version,)).fetchone()[0]
    finally:
        conn.close()
    comments = comments or 0
    matched = matched or 0
    gt = gt or 0
    return {
        "records": records, "scored": ok, "errors": errs,
        "no_ground_truth": nogt, "repos": repos,
        "engine_comments": comments, "matched": matched,
        "precision": matched / comments if comments else 0.0,
        "gt_issues": gt, "matched_gt": matched_gt or 0,
        "recall": (matched_gt or 0) / gt if gt else 0.0,
        "zero_comment_prs": zero,
    }


def by_repo(db_path: str | Path, version: str) -> list[tuple]:
    conn = connect(db_path)
    try:
        return conn.execute(
            """SELECT repo, COUNT(*),
                      SUM(engine_comments), SUM(matched),
                      SUM(gt_issues), SUM(matched_gt)
               FROM prs WHERE version = ? AND status = 'ok'
               GROUP BY repo ORDER BY repo""", (version,)).fetchall()
    finally:
        conn.close()


def by_model(db_path: str | Path, version: str) -> list[tuple]:
    conn = connect(db_path)
    try:
        return conn.execute(
            """SELECT model, COUNT(*),
                      SUM(engine_comments), SUM(matched),
                      SUM(gt_issues), SUM(matched_gt)
               FROM prs WHERE version = ? AND status = 'ok'
               GROUP BY model ORDER BY model""", (version,)).fetchall()
    finally:
        conn.close()


def by_severity(db_path: str | Path, version: str) -> list[tuple]:
    """Engine-comment severity mix with match rates — the slicing the
    JSONL aggregate cannot do without a script. Caveat: `matched` here
    is the token/line matcher's flag (false-match rate ~4/10 in the
    audit's spot-check), not a verified same-finding rate."""
    conn = connect(db_path)
    try:
        return conn.execute(
            """SELECT severity, COUNT(*), SUM(matched)
               FROM engine_comments WHERE version = ?
               GROUP BY severity ORDER BY COUNT(*) DESC""",
            (version,)).fetchall()
    finally:
        conn.close()


def ingest_adjudications(verdicts_path: str | Path, version: str,
                         db_path: str | Path = DEFAULT_DB) -> int:
    """Load blind re-adjudication verdicts ({repo, number, title,
    verdict, evidence}) under a version; returns the verdict count.

    Idempotent: the version's rows are deleted and re-inserted inside
    one transaction (mirroring `ingest`), so a corrected or retracted
    verdict never persists from an earlier file — the noise rate every
    gate is denominated in cannot be contaminated by stale rows.

    Referential integrity: every (repo, number, title) must exist in
    `engine_comments` for that version — a verdict for a comment that
    was never posted is a typo or a fabrication and raises ValueError
    rather than silently adding a data point to the gate rate.

    Attribution integrity: a verdict must resolve to exactly one
    UNMATCHED engine comment. Titles are free text, so a PR can post
    two unmatched comments sharing a title, and the scoped gate rates
    join verdicts to comments BY TITLE — one verdict would then count
    once per matching row, manufacturing "full coverage" and inflating
    the rate (reproduced: a single verdict on a duplicated title made
    `gates` report adj == unmatched with noise 0.0 and precision 1.0).
    Such a verdict cannot be attributed, so it is rejected here rather
    than silently corrupting the rates. Zero duplicate titles exist in
    the current data — this turns that invariant into a loud failure
    instead of a silent one if it ever changes. verdict must be
    tp | hedge | noise.

    One verdict per comment: a file carrying two verdicts for the
    same (repo, number, title) — even with different verdicts — is one
    comment judged twice, and is rejected with the same ValueError
    (previously this surfaced as a raw sqlite3 IntegrityError from the
    table's primary key).
    """
    rows = [json.loads(line) for line in Path(verdicts_path).read_text().splitlines()
            if line.strip()]
    conn = connect(db_path)
    try:
        keys = [(v["repo"], v["number"], v["title"]) for v in rows]
        dupes = sorted(k for k, n in Counter(keys).items() if n > 1)
        if dupes:
            raise ValueError(
                f"{len(dupes)} comment(s) have more than one verdict in "
                f"this file for version {version!r} — a comment is judged "
                "once: "
                + ", ".join(f"{r}#{n} {t!r}" for r, n, t in dupes[:5])
                + (" …" if len(dupes) > 5 else ""))
        known = {(repo, number, title) for repo, number, title in conn.execute(
            "SELECT repo, number, title FROM engine_comments WHERE version = ?",
            (version,))}
        unknown = [(v["repo"], v["number"], v["title"]) for v in rows
                   if (v["repo"], v["number"], v["title"]) not in known]
        if unknown:
            raise ValueError(
                f"{len(unknown)} verdict(s) reference comments not in "
                f"engine_comments for version {version!r}: "
                + ", ".join(f"{r}#{n} {t!r}" for r, n, t in unknown[:5])
                + (" …" if len(unknown) > 5 else ""))
        # one verdict must map to one unmatched comment: the scoped
        # gate rates join by title, so a duplicated unmatched title
        # would multiply one verdict into several data points
        unmatched_counts = {
            (repo, number, title): n for repo, number, title, n in conn.execute(
                "SELECT repo, number, title, COUNT(*) FROM engine_comments "
                "WHERE version = ? AND matched = 0 "
                "GROUP BY repo, number, title", (version,))}
        ambiguous = sorted({(v["repo"], v["number"], v["title"]) for v in rows
                            if unmatched_counts.get(
                                (v["repo"], v["number"], v["title"]), 0) > 1})
        if ambiguous:
            raise ValueError(
                f"{len(ambiguous)} verdict(s) reference a comment title "
                f"shared by multiple unmatched comments for version "
                f"{version!r} — one verdict cannot be attributed to one "
                "comment: "
                + ", ".join(f"{r}#{n} {t!r}" for r, n, t in ambiguous[:5])
                + (" …" if len(ambiguous) > 5 else ""))
        with conn:  # transaction: delete + insert are atomic
            conn.execute("DELETE FROM adjudications WHERE version = ?", (version,))
            for v in rows:
                verdict = v.get("verdict")
                if verdict not in ("tp", "hedge", "noise"):
                    raise ValueError(
                        f"verdict must be tp|hedge|noise, got {verdict!r}")
                conn.execute(
                    "INSERT INTO adjudications VALUES (?,?,?,?,?,?)",
                    (version, v["repo"], v["number"], v["title"],
                     verdict, v.get("evidence", "")))
    finally:
        conn.close()
    return len(rows)


def adjudication_summary(db_path: str | Path, version: str,
                         weak_keys: set | None = None) -> dict:
    """TP/hedge/noise rates over stored verdicts — the rates the gap
    plan's gates are denominated in. Empty dict when no verdicts.

    With `weak_keys` (a set of (repo, number)), the rates are scoped
    to the weak set's *unmatched* engine comments — the population the
    standing protocol adjudicates. Verdicts on matched or strong-set
    comments exist in the store (the referential check accepts them,
    since those comments exist), but they are not that population;
    including them silently corrupts the gate rates.
    """
    conn = connect(db_path)
    try:
        if weak_keys is None:
            rows = conn.execute(
                "SELECT verdict, COUNT(*) FROM adjudications "
                "WHERE version = ? GROUP BY verdict", (version,)).fetchall()
        else:
            joined = conn.execute(
                """SELECT a.repo, a.number, a.verdict
                   FROM adjudications a
                   JOIN engine_comments e
                     ON e.version = a.version AND e.repo = a.repo
                    AND e.number = a.number
                    AND e.title = a.comment_title
                   WHERE a.version = ? AND e.matched = 0""",
                (version,)).fetchall()
            counts: dict[str, int] = {}
            for repo, number, verdict in joined:
                if (repo, number) in weak_keys:
                    counts[verdict] = counts.get(verdict, 0) + 1
            rows = list(counts.items())
    finally:
        conn.close()
    if not rows:
        return {}
    counts = dict(rows)
    total = sum(counts.values())
    return {
        "total": total,
        "tp": counts.get("tp", 0), "hedge": counts.get("hedge", 0),
        "noise": counts.get("noise", 0),
        "noise_rate": counts.get("noise", 0) / total,
        "hedge_rate": counts.get("hedge", 0) / total,
        "tp_rate": counts.get("tp", 0) / total,
    }


# ── Week-1 gates (reports/gaps-and-plan.md — the spec) ────────────────
#
# Frozen baselines: the weak set posts 102 comments (42 PRs) and the
# strong set's human-matched precision is 0.809. Gate 1's noise bar is
# not a constant: it is gate 2's requirement restated on the run's own
# matched/posted mix (see gates() below), so the two gates cannot
# contradict.
GATE_TP_MIN = 0.85                    # true-precision bar (gate 2)
GATE_WEAKA_PRS_MIN = 25               # of the 42 weak-A PRs that post
GATE_WEAK_COMMENTS_MIN = 60           # of the baseline 102 weak-set comments
GATE_STRONG_PRECISION_MIN = 182 / 225  # the strong set's own frozen
                                       # baseline, exact (0.8089 — not
                                       # the rounded 0.809, which would
                                       # false-fail on float boundary)


def _set_entries(sets_dir: str | Path, name: str) -> list[dict]:
    return [json.loads(line) for line in
            (Path(sets_dir) / f"{name}.jsonl").read_text().splitlines()
            if line.strip()]


def gates(db_path: str | Path, version: str,
          sets_dir: str | Path = "eval/sets") -> dict:
    """Compute the Week-1 gates for a scored+adjudicated version.

    Returns per-gate measured/threshold/pass rows. pass=None means
    unevaluable and is itself a signal: gates 1-2 need stored verdicts
    covering *every* unmatched weak comment (the protocol's exhaustive
    exhaustive adjudication — a partial sample cannot manufacture a
    pass by extrapolation), and gate 5 needs the strong-set run
    ingested under the same version (reporting precision 0.000 there
    would claim a regression that was never measured). The set-scoped
    weak_recall context number follows the same rule: n/a until every
    weak-set PR has a scored record, because a run missing stratum B
    (whose PRs contribute only zeros) would otherwise inflate it
    across the Week-2 bar indistinguishably from every other gate.
    The CLI exits non-zero while any gate is None — an incomplete
    protocol is not a passing one.
    """
    weak_entries = _set_entries(sets_dir, "weak")
    weak = {(e["repo"], e["number"]) for e in weak_entries}
    weaka = {(e["repo"], e["number"]) for e in weak_entries
             if e.get("stratum", "").startswith("A")}
    strong = {(e["repo"], e["number"])
              for e in _set_entries(sets_dir, "strong")}
    conn = connect(db_path)
    try:
        rows = conn.execute(
            """SELECT repo, number, engine_comments, matched,
                      gt_issues, matched_gt FROM prs
               WHERE version = ? AND status = 'ok'""", (version,)).fetchall()
        # weak PRs with a completed record — 'ok' or 'no-ground-truth'
        # are finished measurements; 'error' is not
        scored_keys = {(r[0], r[1]) for r in conn.execute(
            """SELECT repo, number FROM prs WHERE version = ?
               AND status IN ('ok', 'no-ground-truth')""",
            (version,))}
    finally:
        conn.close()

    posted_by_pr = {(r[0], r[1]): (r[2] or 0, r[3] or 0) for r in rows}
    weak_prs = [posted_by_pr.get(k, (0, 0)) for k in weak]
    strong_prs = [posted_by_pr.get(k, (0, 0)) for k in strong]
    posted = sum(e for e, _ in weak_prs)
    matched = sum(m for _, m in weak_prs)
    unmatched = posted - matched
    weaka_posted = sum(1 for k in weaka
                       if posted_by_pr.get(k, (0, 0))[0] > 0)
    strong_e = sum(e for e, _ in strong_prs)
    strong_m = sum(m for _, m in strong_prs)
    # None, not 0.0, when no strong-set PR was scored under this
    # version — a mid-protocol check must not read as a measured
    # 0.000 regression.
    strong_prec = strong_m / strong_e if strong_e else None
    # Set-scoped recall — the Week-2 go/no-go's first bullet. Not a
    # gate row: the gate exit code stays Week-1-only. It is a measured
    # context number so the Week-2 criterion needs no hand arithmetic.
    # n/a unless EVERY weak PR has a scored record: stratum-B PRs
    # contribute only zeros, so a run missing them is indistinguishable
    # in every other gate yet would shrink the denominator and inflate
    # the figure across the Week-2 bar (7/1097 -> 7/320 at the frozen
    # baseline) — the round-5 split-run class, unique to this field.
    weak_scored = len(weak & scored_keys)
    weak_gt = sum(r[4] or 0 for r in rows if (r[0], r[1]) in weak)
    weak_matched_gt = sum(r[5] or 0 for r in rows if (r[0], r[1]) in weak)
    weak_recall = (weak_matched_gt / weak_gt
                   if weak_gt and weak_scored == len(weak) else None)

    # The gate rates are denominated in the weak set's *unmatched*
    # engine comments, adjudicated exhaustively (the standing
    # protocol). Scoped so a stray verdict on a matched or strong-set
    # comment cannot move them, and gated on full coverage so a
    # partial sample cannot manufacture a pass by extrapolation.
    adj = adjudication_summary(db_path, version, weak_keys=weak)
    adj_total = adj.get("total", 0)
    tp_n, noise_n = adj.get("tp", 0), adj.get("noise", 0)
    full_coverage = bool(adj) and unmatched > 0 and adj_total == unmatched
    if full_coverage:
        tp_rate = tp_n / adj_total
        noise = noise_n / adj_total
        true_prec = (matched + unmatched * tp_rate) / posted
        # Gate 1's bar is gate 2's requirement restated as a noise
        # rate: noise <= 1 - max(0, 0.85*posted - matched)/unmatched.
        # Derived per-run because a hardcoded bar (the baseline's
        # 0.1611) contradicts gate 2 at any other matched/posted mix —
        # posted=60, matched=7 admits noise up to 16.98% while gate 2
        # still passes, so a hardcoded bar fails runs gate 2 accepts.
        r = max(0, 85 * posted - 100 * matched)
        noise_max = (100 * unmatched - r) / (100 * unmatched)
        # Exact integer comparisons: the float forms land one ulp low
        # at exact boundaries — posted=300, matched=11, tp=244 of 289
        # is exactly at the 0.85 bar but computes
        # 0.8499999999999999 and would false-FAIL. In this form
        # gate-2-pass implies gate-1-pass by construction.
        gate1_ok = 100 * noise_n <= 100 * unmatched - r
        gate2_ok = 100 * (matched + tp_n) >= 85 * posted
    else:
        tp_rate = noise = true_prec = noise_max = None
        gate1_ok = gate2_ok = None

    def gate(name, measured, threshold, ok):
        return {"gate": name, "measured": measured,
                "threshold": threshold, "pass": ok}

    return {
        "weak_posted": posted, "weak_matched": matched,
        "weak_unmatched": unmatched, "weaka_prs_posting": weaka_posted,
        "strong_precision": strong_prec, "strong_posted": strong_e,
        "adjudicated": adj.get("total", 0), "weak_recall": weak_recall,
        "weak_scored": weak_scored, "weak_total": len(weak),
        "rows": [
            gate("noise <= live bar (implied by gate 2)", noise, noise_max,
                 gate1_ok),
            gate("true precision >= 0.85", true_prec, GATE_TP_MIN,
                 gate2_ok),
            gate("weak-A PRs posting >= 25", weaka_posted,
                 GATE_WEAKA_PRS_MIN, weaka_posted >= GATE_WEAKA_PRS_MIN),
            gate("weak-set comments >= 60", posted,
                 GATE_WEAK_COMMENTS_MIN, posted >= GATE_WEAK_COMMENTS_MIN),
            gate("strong-set precision >= 0.809", strong_prec,
                 GATE_STRONG_PRECISION_MIN,
                 (strong_prec >= GATE_STRONG_PRECISION_MIN)
                 if strong_prec is not None else None),
        ],
    }


def versions(db_path: str | Path) -> list[tuple]:
    conn = connect(db_path)
    try:
        return conn.execute(
            "SELECT version, source, ingested_at, records "
            "FROM scoring_versions ORDER BY version").fetchall()
    finally:
        conn.close()


def _print_report(agg: dict, version: str) -> None:
    print(f"version: {version}")
    print(f"  records {agg['records']}  scored {agg['scored']}  "
          f"no-gt {agg['no_ground_truth']}  errors {agg['errors']}  "
          f"repos {agg['repos']}")
    print(f"  engine comments {agg['engine_comments']}  "
          f"matched {agg['matched']}  precision {agg['precision']:.3f}")
    print(f"  human comments {agg['gt_issues']}  "
          f"matched {agg['matched_gt']}  recall {agg['recall']:.3f}")
    print(f"  PRs with zero comments {agg['zero_comment_prs']}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default=str(DEFAULT_DB))
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_ing = sub.add_parser("ingest", help="load a results JSONL under a version")
    p_ing.add_argument("results")
    p_ing.add_argument("--version", required=True)

    p_adj = sub.add_parser("ingest-adjudications",
                           help="load blind re-adjudication verdicts JSONL")
    p_adj.add_argument("verdicts")
    p_adj.add_argument("--version", required=True)

    p_sum = sub.add_parser("adjudications",
                           help="TP/hedge/noise rates for a version")
    p_sum.add_argument("--version", required=True)

    p_gate = sub.add_parser("gates",
                            help="compute the Week-1 gates for a version")
    p_gate.add_argument("--version", required=True)
    p_gate.add_argument("--sets", default="eval/sets",
                        help="iteration sets directory")

    p_rep = sub.add_parser("report", help="aggregate report for a version")
    p_rep.add_argument("--version", required=True)

    sub.add_parser("versions", help="list stored versions")
    args = ap.parse_args(argv)

    if args.cmd == "ingest":
        n = ingest(args.results, args.version, args.db)
        print(f"ingested {n} records from {args.results} "
              f"as version '{args.version}' into {args.db}")
        return 0
    if args.cmd == "ingest-adjudications":
        n = ingest_adjudications(args.verdicts, args.version, args.db)
        print(f"ingested {n} verdicts from {args.verdicts} "
              f"as version '{args.version}' into {args.db}")
        return 0
    if args.cmd == "adjudications":
        summary = adjudication_summary(args.db, args.version)
        if not summary:
            print(f"no adjudication verdicts for version '{args.version}'")
            return 1
        print(f"adjudications for '{args.version}': {summary['total']} verdicts")
        print(f"  tp    {summary['tp']:4d}  ({summary['tp_rate']:.1%})")
        print(f"  hedge {summary['hedge']:4d}  ({summary['hedge_rate']:.1%})")
        print(f"  noise {summary['noise']:4d}  ({summary['noise_rate']:.1%})")
        return 0
    if args.cmd == "gates":
        g = gates(args.db, args.version, args.sets)
        recall = (f"{g['weak_recall']:.3f}"
                  if g["weak_recall"] is not None
                  else f"n/a ({g['weak_scored']}/{g['weak_total']} "
                       "weak PRs scored)")
        print(f"gates for '{args.version}' "
              f"(weak: {g['weak_posted']} posted / {g['weak_matched']} matched / "
              f"{g['weak_unmatched']} unmatched; strong: {g['strong_posted']} "
              f"posted; {g['adjudicated']} adjudicated; "
              f"weak-A PRs posting: {g['weaka_prs_posting']}; "
              f"weak-set recall: {recall})")

        def fmt(v):
            return (f"{v:.3f}" if isinstance(v, float)
                    else "n/a" if v is None else str(v))

        for row in g["rows"]:
            mark = {True: "PASS", False: "FAIL", None: "n/a"}[row["pass"]]
            print(f"  [{mark:>4s}] {row['gate']}: "
                  f"{fmt(row['measured'])} (bar {fmt(row['threshold'])})")
        return 0 if all(r["pass"] for r in g["rows"]) else 1
    if args.cmd == "versions":
        for v, source, at, n in versions(args.db):
            print(f"{v:12s} {n:5d} records  {source}  ({at})")
        return 0
    # report
    agg = aggregate(args.db, args.version)
    _print_report(agg, args.version)
    print("\nby repo:")
    for repo, prs, e, m_, g, mg in by_repo(args.db, args.version):
        print(f"  {repo:28s} {prs:4d} PRs  {e:4d} comments  "
              f"{m_:4d} matched  prec {m_ / e if e else 0:.3f}  "
              f"recall {mg / g if g else 0:.3f}")
    print("\nby model:")
    for model, prs, e, m_, g, mg in by_model(args.db, args.version):
        print(f"  {model:28s} {prs:4d} PRs  {e:4d} comments  "
              f"{m_:4d} matched  prec {m_ / e if e else 0:.3f}  "
              f"recall {mg / g if g else 0:.3f}")
    print("\nengine severity mix:")
    for sev, n, m_ in by_severity(args.db, args.version):
        print(f"  {sev:8s} {n:4d}  matched {m_:4d}  ({m_ / n:.1%})" if n else "")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
