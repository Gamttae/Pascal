"""SQLite store for benchmark scores — the long-term home for results.

JSONL results files are append-only run artifacts: fine for one run,
painful once there are many versions to compare. This module loads any
results JSONL into `data/scores.db` under a *version* label (e.g.
`original`, `rescored`, `v5-prompt`), then answers the aggregate
questions with SQL instead of ad-hoc scripts:

- `ingest` — load a results file under a version (idempotent: re-running
  replaces that version's rows)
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

    unset PYTHONPATH
    .venv/bin/python -m eval.store ingest data/results-rescored.jsonl --version rescored
    .venv/bin/python -m eval.store report --version rescored
    .venv/bin/python -m eval.store versions
"""
from __future__ import annotations

import argparse
import json
import sqlite3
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
CREATE INDEX IF NOT EXISTS idx_prs_version ON prs(version);
CREATE INDEX IF NOT EXISTS idx_comments_version ON engine_comments(version, severity);
CREATE INDEX IF NOT EXISTS idx_gt_version ON gt_issues(version, severity);
"""


def connect(db_path: str | Path = DEFAULT_DB) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.executescript(SCHEMA)
    return conn


def ingest(results_path: str | Path, version: str,
           db_path: str | Path = DEFAULT_DB) -> int:
    """Load a results JSONL under `version`; returns the record count.

    Idempotent: the version's rows are deleted and re-inserted inside
    one transaction, so a re-ingest after a scoring fix replaces the
    stale numbers instead of duplicating them.
    """
    recs = [json.loads(line) for line in Path(results_path).read_text().splitlines()
            if line.strip()]
    conn = connect(db_path)
    try:
        with conn:  # transaction: delete + insert are atomic
            conn.execute("DELETE FROM prs WHERE version = ?", (version,))
            conn.execute("DELETE FROM engine_comments WHERE version = ?", (version,))
            conn.execute("DELETE FROM gt_issues WHERE version = ?", (version,))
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
    JSONL aggregate cannot do without a script."""
    conn = connect(db_path)
    try:
        return conn.execute(
            """SELECT severity, COUNT(*), SUM(matched)
               FROM engine_comments WHERE version = ?
               GROUP BY severity ORDER BY COUNT(*) DESC""",
            (version,)).fetchall()
    finally:
        conn.close()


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

    p_rep = sub.add_parser("report", help="aggregate report for a version")
    p_rep.add_argument("--version", required=True)

    sub.add_parser("versions", help="list stored versions")
    args = ap.parse_args(argv)

    if args.cmd == "ingest":
        n = ingest(args.results, args.version, args.db)
        print(f"ingested {n} records from {args.results} "
              f"as version '{args.version}' into {args.db}")
        return 0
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
