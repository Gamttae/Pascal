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
        precision, recall, record_fingerprint)
    engine_comments(version, repo, number, path, line, severity,
        category, title, body, confidence, matched, comment_index,
        matched_issue_id)
    gt_issues(version, repo, number, id, kind, severity, title,
        description, files, matched)
    adjudications(version, repo, number, comment_title, verdict, evidence,
        record_fingerprint, comment_index)
    match_adjudications(version, repo, number, comment_index, issue_id,
        verdict, evidence, repo_base_sha, repo_head_sha)

`ingest` loads results JSONL; `ingest_adjudications` loads verdict JSONL ({repo, number, title, verdict,
evidence, record_fingerprint, comment_index}). Current score versions require
the fingerprint/index pair and verify it against the ingested result and
comment. Exhaustive worklists must also pass
`scripts/adjudicate_worklist.py validate` against the current results file
and sets before ingesting. The table remains title-keyed, so duplicate
unmatched titles fail closed. Additive migrations retain legacy title-only
rows, but summaries and gates exclude them as unverified and report their
count. This lets the blind
re-adjudication protocol's output live next to the scores it
qualifies; `adjudication_summary` turns blind verdicts into noise/hedge/TP rates.
Separate exact-pair audits establish whether matcher-positive comments
correspond to the claimed ground-truth issue; gates count only `same`
pairs as verified matches and add `different`/`ambiguous` pairs to the
blind unmatched worklist. Raw aggregate precision/recall remain labeled
mechanical and are not truth estimates.

    unset PYTHONPATH
    .venv/bin/python -m eval.store ingest data/results-rescored.jsonl --version rescored
    .venv/bin/python -m eval.store ingest-adjudications verdicts.jsonl --version rescored
    .venv/bin/python -m eval.store ingest-match-adjudications pair-verdicts.jsonl --version rescored
    .venv/bin/python -m eval.store adjudications --version rescored
    .venv/bin/python -m eval.store gates --version <tag> --sets eval/sets
    .venv/bin/python -m eval.store goals --version <full-tag> \
        --manifest data/full-pinned-manifest.jsonl \
        --corpus-identity eval/full_corpus_identity.json
    .venv/bin/python -m eval.store report --version rescored
    .venv/bin/python -m eval.store versions
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from .comment_match import comment_match_pairs, record_fingerprint
from .manifest_identity import load_corpus_identity, validate_corpus_identity
from .result_validation import is_complete_success_record

DEFAULT_DB = Path("data/scores.db")
_SHA_RE = re.compile(r"^(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})$")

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
    record_fingerprint TEXT,
    repo_base_sha   TEXT,
    repo_head_sha   TEXT,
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
    matched    INTEGER NOT NULL,
    comment_index INTEGER,
    matched_issue_id TEXT
);
CREATE TABLE IF NOT EXISTS gt_issues (
    version     TEXT NOT NULL,
    repo        TEXT NOT NULL,
    number      INTEGER NOT NULL,
    id          TEXT NOT NULL,
    kind        TEXT,
    line        INTEGER,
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
    record_fingerprint TEXT,
    comment_index INTEGER,
    repo_base_sha TEXT,
    repo_head_sha TEXT,
    PRIMARY KEY (version, repo, number, comment_title)
);
CREATE TABLE IF NOT EXISTS match_adjudications (
    version TEXT NOT NULL,
    repo TEXT NOT NULL,
    number INTEGER NOT NULL,
    record_fingerprint TEXT NOT NULL,
    comment_index INTEGER NOT NULL,
    issue_id TEXT NOT NULL,
    verdict TEXT NOT NULL CHECK (verdict IN ('same', 'different', 'ambiguous')),
    evidence TEXT NOT NULL,
    repo_base_sha TEXT NOT NULL,
    repo_head_sha TEXT NOT NULL,
    PRIMARY KEY (version, repo, number, comment_index)
);
CREATE INDEX IF NOT EXISTS idx_prs_version ON prs(version);
CREATE INDEX IF NOT EXISTS idx_comments_version ON engine_comments(version, severity);
CREATE INDEX IF NOT EXISTS idx_gt_version ON gt_issues(version, severity);
CREATE INDEX IF NOT EXISTS idx_adjudications_version ON adjudications(version);
"""


def connect(db_path: str | Path = DEFAULT_DB) -> sqlite3.Connection:
    """Open the store and add missing source-identity columns in place.

    The additive migration preserves legacy rows; verdicts without identity
    remain stored but are surfaced as unverified and excluded from quality
    summaries until the source run is re-ingested and re-adjudicated.
    """
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(SCHEMA)
        conn.execute("BEGIN IMMEDIATE")
        for table, name, declaration in (
            ("prs", "record_fingerprint", "TEXT"),
            ("prs", "repo_base_sha", "TEXT"),
            ("prs", "repo_head_sha", "TEXT"),
            ("engine_comments", "comment_index", "INTEGER"),
            ("engine_comments", "matched_issue_id", "TEXT"),
            ("gt_issues", "line", "INTEGER"),
            ("adjudications", "record_fingerprint", "TEXT"),
            ("adjudications", "comment_index", "INTEGER"),
            ("adjudications", "repo_base_sha", "TEXT"),
            ("adjudications", "repo_head_sha", "TEXT"),
        ):
            columns = {
                row[1] for row in conn.execute(f"PRAGMA table_info({table})")
            }
            if name not in columns:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")
        conn.commit()
    except Exception:
        conn.rollback()
        conn.close()
        raise
    return conn


def connect_readonly(db_path: str | Path = DEFAULT_DB) -> sqlite3.Connection:
    """Open an existing score store without creating or migrating it."""
    path = Path(db_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"read-only score store does not exist: {path}")
    conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    conn.execute("PRAGMA query_only=ON")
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
    run_spend_validator = None
    for record in recs:
        if record.get("status") != "ok":
            continue
        run_bound = "benchmark_run" in record
        if not is_complete_success_record(record, verify_matcher=run_bound):
            raise ValueError(
                f"invalid status=ok score record for "
                f"{record.get('repo')}#{record.get('number')}"
            )
        if run_bound:
            if run_spend_validator is None:
                from eval.benchmark import run_bound_spend_error

                run_spend_validator = run_bound_spend_error
            spend_error = run_spend_validator(record)
            if spend_error is not None:
                raise ValueError(
                    f"invalid persisted spend evidence for "
                    f"{record.get('repo')}#{record.get('number')}: {spend_error}"
                )
    conn = connect(db_path)
    try:
        with conn:  # transaction: delete + insert are atomic
            conn.execute("DELETE FROM prs WHERE version = ?", (version,))
            conn.execute("DELETE FROM engine_comments WHERE version = ?", (version,))
            conn.execute("DELETE FROM gt_issues WHERE version = ?", (version,))
            conn.execute("DELETE FROM adjudications WHERE version = ?", (version,))
            conn.execute("DELETE FROM match_adjudications WHERE version = ?", (version,))
            for r in recs:
                repo, number = r["repo"], r["number"]
                m = r.get("metrics") or {}
                conn.execute(
                    """INSERT INTO prs (
                           version, repo, number, status, model, min_confidence,
                           reasoning, title, engine_comments, matched, nits,
                           gt_issues, matched_gt, precision, recall,
                           record_fingerprint, repo_base_sha, repo_head_sha
                       ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        version,
                        repo,
                        number,
                        r.get("status", "?"),
                        r.get("model"),
                        r.get("min_confidence"),
                        r.get("reasoning"),
                        r.get("title"),
                        m.get("engine_comments"),
                        m.get("matched"),
                        m.get("nits"),
                        m.get("gt_issues"),
                        m.get("matched_gt"),
                        m.get("precision"),
                        m.get("recall"),
                        record_fingerprint(r),
                        r.get("repo_base_sha"),
                        r.get("repo_head_sha"),
                    ),
                )
                if r.get("status") == "ok" and "matched" not in r:
                    raise ValueError(
                        f"scored record lacks matched-comment records for {repo}#{number}"
                    )
                comments = r.get("engine_comments", [])
                try:
                    matched_pairs = comment_match_pairs(comments, r.get("matched", []))
                except ValueError as exc:
                    raise ValueError(
                        f"invalid comment matches for {repo}#{number}: {exc}"
                    ) from exc
                issue_by_index = {
                    index: row.get("issue_id") for index, row in matched_pairs
                }
                for comment_index, c in enumerate(comments):
                    is_matched = comment_index in issue_by_index
                    conn.execute(
                        """INSERT INTO engine_comments (
                               version, repo, number, path, line, severity,
                               category, title, body, confidence, matched,
                               comment_index, matched_issue_id
                           ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            version,
                            repo,
                            number,
                            c.get("path"),
                            c.get("line"),
                            c.get("severity"),
                            c.get("category"),
                            c.get("title"),
                            c.get("body"),
                            c.get("confidence"),
                            int(is_matched),
                            comment_index,
                            issue_by_index.get(comment_index),
                        ),
                    )
                for i in r.get("gt_issues", []):
                    conn.execute(
                        "INSERT INTO gt_issues "
                        "(version, repo, number, id, kind, line, severity, title, "
                        "description, files, matched) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (version, repo, number, i.get("id"), i.get("kind"),
                         i.get("line"),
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
    conn = connect_readonly(db_path)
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
    conn = connect_readonly(db_path)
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
    conn = connect_readonly(db_path)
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
    conn = connect_readonly(db_path)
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
    """Load blind re-adjudication verdicts with exact source identity
    (`repo`, `number`, `title`, `verdict`, `evidence`,
    `record_fingerprint`, `comment_index`) under a version; returns the count.

    Current score versions require `record_fingerprint` and `comment_index`
    on every verdict. Both are checked against the stored scored PR and exact
    comment occurrence, then persisted for exact summary joins. Re-ingest a
    legacy score version before adding verdicts because its old rows lack the
    source identity metadata. The title primary key remains for compatibility;
    ambiguous duplicate unmatched titles are still rejected.

    Idempotent: the version's rows are deleted and re-inserted inside one
    transaction, so a corrected or retracted verdict never persists from an
    earlier file. A `BEGIN IMMEDIATE` lock covers validation against the score
    rows and their replacement, serializing this import with score re-ingest.

    Referential integrity: every (repo, number, title) must exist in
    `engine_comments` for that version — a verdict for a comment that
    was never posted is a typo or a fabrication and raises ValueError
    rather than silently adding a data point to the gate rate.

    Attribution integrity: a verdict must resolve to exactly one
    UNMATCHED engine comment. Titles are free text, so a PR can post
    two unmatched comments sharing a title, and the title-keyed table
    cannot represent both. Such a verdict would otherwise manufacture
    "full coverage" and inflate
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
        conn.execute("BEGIN IMMEDIATE")
        # Keep identity validation and replacement serialized with score re-ingest.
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
        record_fingerprints = {}
        source_refs = {}
        for repo, number, fingerprint, base_sha, head_sha in conn.execute(
            "SELECT repo, number, record_fingerprint, repo_base_sha, repo_head_sha "
            "FROM prs WHERE version = ?",
            (version,),
        ):
            record_key = (repo, number)
            record_fingerprints[record_key] = fingerprint
            source_refs[record_key] = (base_sha, head_sha)
        comments_by_index = {
            (repo, number, index): title
            for repo, number, index, title in conn.execute(
                "SELECT repo, number, comment_index, title "
                "FROM engine_comments WHERE version = ?",
                (version,),
            )
        }
        for v in rows:
            record_key = (v["repo"], v["number"])
            current_fingerprint = record_fingerprints.get(record_key)
            provided_fingerprint = v.get("record_fingerprint")
            comment_index = v.get("comment_index")
            if current_fingerprint is None:
                raise ValueError(
                    f"scored record lacks a persisted record fingerprint for "
                    f"{v['repo']}#{v['number']} — re-ingest its results before adjudicating"
                )
            if (
                not isinstance(provided_fingerprint, str)
                or not isinstance(comment_index, int)
                or isinstance(comment_index, bool)
                or comment_index < 0
            ):
                raise ValueError(
                    f"verdict must include a record fingerprint and valid comment_index "
                    f"for {v['repo']}#{v['number']} {v['title']!r}"
                )
            if provided_fingerprint != current_fingerprint:
                raise ValueError(
                    f"record fingerprint mismatch for {v['repo']}#{v['number']} "
                    f"{v['title']!r}"
                )
            stored_refs = source_refs.get(record_key)
            if stored_refs is None or any(
                not isinstance(ref, str) or not _SHA_RE.fullmatch(ref)
                for ref in stored_refs
            ):
                raise ValueError(
                    f"scored record lacks valid base/head SHAs for "
                    f"{v['repo']}#{v['number']} — re-ingest a run with exact refs"
                )
            for field, stored_ref, label in (
                ("repo_base_sha", stored_refs[0], "base"),
                ("repo_head_sha", stored_refs[1], "head"),
            ):
                if not isinstance(v.get(field), str) or v[field] != stored_ref:
                    raise ValueError(
                        f"{label} SHA mismatch for {v['repo']}#{v['number']} "
                        f"{v['title']!r}"
                    )
            comment_key = (v["repo"], v["number"], comment_index)
            if (
                comment_key not in comments_by_index
                or comments_by_index[comment_key] != v["title"]
            ):
                raise ValueError(
                    f"comment_index does not identify title on "
                    f"{v['repo']}#{v['number']} index={comment_index}: {v['title']!r}"
                )
        # one verdict must map to one unmatched comment: the scoped
        # gate rates join by title, so a duplicated unmatched title
        # would multiply one verdict into several data points
        unmatched_counts = {
            (repo, number, title): n
            for repo, number, title, n in conn.execute(
                """SELECT e.repo, e.number, e.title, COUNT(*)
                   FROM engine_comments e
                   LEFT JOIN match_adjudications m
                     ON m.version = e.version AND m.repo = e.repo
                    AND m.number = e.number AND m.comment_index = e.comment_index
                   WHERE e.version = ?
                     AND (e.matched = 0 OR m.verdict IN ('different', 'ambiguous'))
                   GROUP BY e.repo, e.number, e.title""",
                (version,),
            )
        }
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
        with conn:  # commit the validation and replacement transaction
            conn.execute("DELETE FROM adjudications WHERE version = ?", (version,))
            for v in rows:
                verdict = v.get("verdict")
                if verdict not in ("tp", "hedge", "noise"):
                    raise ValueError(
                        f"verdict must be tp|hedge|noise, got {verdict!r}")
                conn.execute(
                    """INSERT INTO adjudications (
                           version, repo, number, comment_title, verdict,
                           evidence, record_fingerprint, comment_index,
                           repo_base_sha, repo_head_sha
                       ) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (
                        version,
                        v["repo"],
                        v["number"],
                        v["title"],
                        verdict,
                        v.get("evidence", ""),
                        v.get("record_fingerprint"),
                        v.get("comment_index"),
                        v.get("repo_base_sha"),
                        v.get("repo_head_sha"),
                    ),
                )
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return len(rows)


def ingest_match_adjudications(
    verdicts_path: str | Path,
    version: str,
    db_path: str | Path = DEFAULT_DB,
) -> int:
    """Persist an exhaustive, separate audit of matcher-positive pairs."""
    rows = [
        json.loads(line)
        for line in Path(verdicts_path).read_text().splitlines()
        if line.strip()
    ]
    conn = connect(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        expected = {}
        for repo, number, fingerprint, index, issue_id, base_sha, head_sha in conn.execute(
            """SELECT e.repo, e.number, p.record_fingerprint, e.comment_index,
                      e.matched_issue_id, p.repo_base_sha, p.repo_head_sha
               FROM engine_comments e JOIN prs p
                 ON p.version = e.version AND p.repo = e.repo AND p.number = e.number
               WHERE e.version = ? AND e.matched = 1""",
            (version,),
        ):
            if (
                not isinstance(fingerprint, str)
                or not isinstance(index, int)
                or isinstance(index, bool)
                or not isinstance(issue_id, str)
                or not issue_id
                or not isinstance(base_sha, str)
                or not _SHA_RE.fullmatch(base_sha)
                or not isinstance(head_sha, str)
                or not _SHA_RE.fullmatch(head_sha)
            ):
                raise ValueError(
                    f"matched engine comment lacks exact issue/source identity on "
                    f"{repo}#{number} index={index}"
                )
            issue = conn.execute(
                "SELECT matched FROM gt_issues WHERE version = ? AND repo = ? "
                "AND number = ? AND id = ?",
                (version, repo, number, issue_id),
            ).fetchone()
            if issue is None or issue[0] != 1:
                raise ValueError(
                    f"matched issue id {issue_id!r} is not a matched ground-truth issue "
                    f"on {repo}#{number} index={index}"
                )
            expected[(repo, number, index)] = (
                fingerprint,
                issue_id,
                base_sha,
                head_sha,
            )

        seen = set()
        normalized = []
        for verdict in rows:
            if not isinstance(verdict, dict):
                raise ValueError("matched-audit verdict row must be an object")
            repo, number = verdict.get("repo"), verdict.get("number")
            index = verdict.get("comment_index")
            if (
                not isinstance(repo, str)
                or isinstance(number, bool)
                or not isinstance(number, int)
                or isinstance(index, bool)
                or not isinstance(index, int)
                or index < 0
            ):
                raise ValueError("matched-audit verdict has an invalid PR/comment identity")
            key = (repo, number, index)
            if key in seen:
                raise ValueError(f"matched pair has more than one audit verdict: {repo}#{number} index={index}")
            seen.add(key)
            expected_identity = expected.get(key)
            if expected_identity is None:
                raise ValueError(f"matched-audit verdict is outside matched comments: {repo}#{number} index={index}")
            fingerprint, issue_id, base_sha, head_sha = expected_identity
            if verdict.get("record_fingerprint") != fingerprint:
                raise ValueError(f"record fingerprint mismatch on {repo}#{number} index={index}")
            if verdict.get("issue_id") != issue_id:
                raise ValueError(f"issue id mismatch on {repo}#{number} index={index}")
            if verdict.get("repo_base_sha") != base_sha:
                raise ValueError(f"base SHA mismatch on {repo}#{number} index={index}")
            if verdict.get("repo_head_sha") != head_sha:
                raise ValueError(f"head SHA mismatch on {repo}#{number} index={index}")
            label = verdict.get("verdict")
            if label not in {"same", "different", "ambiguous"}:
                raise ValueError(f"matched-audit verdict must be same|different|ambiguous on {repo}#{number} index={index}")
            evidence = verdict.get("evidence")
            if not isinstance(evidence, str) or not evidence.strip():
                raise ValueError(f"empty matched-audit evidence on {repo}#{number} index={index}")
            normalized.append(
                (version, repo, number, fingerprint, index, issue_id, label, evidence, base_sha, head_sha)
            )
        missing = sorted(set(expected) - seen)
        if missing:
            raise ValueError(
                f"matched-audit verdict union is incomplete: {len(missing)} matched pair(s) missing; "
                + ", ".join(f"{repo}#{number} index={index}" for repo, number, index in missing[:5])
            )
        conn.execute("DELETE FROM match_adjudications WHERE version = ?", (version,))
        conn.executemany(
            """INSERT INTO match_adjudications (
                   version, repo, number, record_fingerprint, comment_index,
                   issue_id, verdict, evidence, repo_base_sha, repo_head_sha
               ) VALUES (?,?,?,?,?,?,?,?,?,?)""",
            normalized,
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return len(rows)


def matched_audit_summary(db_path: str | Path, version: str) -> dict:
    """Return exact-identity matched-pair audit coverage and same counts."""
    conn = connect_readonly(db_path)
    try:
        expected = {}
        invalid_expected = False
        for repo, number, fingerprint, index, issue_id, base_sha, head_sha in conn.execute(
            """SELECT e.repo, e.number, p.record_fingerprint, e.comment_index,
                      e.matched_issue_id, p.repo_base_sha, p.repo_head_sha
               FROM engine_comments e JOIN prs p
                 ON p.version = e.version AND p.repo = e.repo AND p.number = e.number
               WHERE e.version = ? AND e.matched = 1""",
            (version,),
        ):
            if (
                not isinstance(fingerprint, str)
                or isinstance(index, bool)
                or not isinstance(index, int)
                or not isinstance(issue_id, str)
                or not issue_id
                or not isinstance(base_sha, str)
                or not _SHA_RE.fullmatch(base_sha)
                or not isinstance(head_sha, str)
                or not _SHA_RE.fullmatch(head_sha)
            ):
                invalid_expected = True
                continue
            expected[(repo, number, index)] = (
                fingerprint,
                issue_id,
                base_sha,
                head_sha,
            )
        audits = {}
        for repo, number, fingerprint, index, issue_id, verdict, base_sha, head_sha in conn.execute(
            """SELECT repo, number, record_fingerprint, comment_index,
                      issue_id, verdict, repo_base_sha, repo_head_sha
               FROM match_adjudications WHERE version = ?""",
            (version,),
        ):
            audits[(repo, number, index)] = (
                fingerprint,
                issue_id,
                base_sha,
                head_sha,
                verdict,
            )
    finally:
        conn.close()
    complete = (
        not invalid_expected
        and set(expected) == set(audits)
        and all(
            audits[key][:4] == expected[key]
            for key in expected
        )
    )
    same_by_pr: dict[tuple[str, int], int] = {}
    same = different = ambiguous = 0
    for (repo, number, _), audit in audits.items():
        verdict = audit[4]
        if verdict == "same":
            same += 1
            same_by_pr[(repo, number)] = same_by_pr.get((repo, number), 0) + 1
        elif verdict == "different":
            different += 1
        elif verdict == "ambiguous":
            ambiguous += 1
    return {
        "complete": complete,
        "expected": len(expected),
        "audited": len(audits),
        "same": same,
        "different": different,
        "ambiguous": ambiguous,
        "same_by_pr": same_by_pr,
    }


def adjudication_summary(
    db_path: str | Path,
    version: str,
    weak_keys: set | None = None,
    *,
    include_audited_false_matches: bool = False,
) -> dict:
    """TP/hedge/noise rates over stored verdicts — the rates the gap
    plan's gates are denominated in. Only exact-identity rows contribute.
    Legacy rows without source identity remain stored but are excluded and
    reported as `unverified_total`. Empty dict when no verdict rows exist.

    With `weak_keys` (a set of (repo, number)), the rates are scoped
    to the weak set's *unmatched* engine comments — the population the
    standing protocol adjudicates. Verdicts on matched or strong-set
    comments exist in the store (the referential check accepts them,
    since those comments exist), but they are not that population;
    including them silently corrupts the gate rates.
    """
    conn = connect_readonly(db_path)
    try:
        unverified_total = conn.execute(
            """SELECT COUNT(*) FROM adjudications a
               WHERE a.version = ? AND NOT EXISTS (
                   SELECT 1 FROM prs p
                   JOIN engine_comments e
                     ON e.version = p.version AND e.repo = p.repo
                    AND e.number = p.number
                   WHERE p.version = a.version AND p.repo = a.repo
                     AND p.number = a.number
                     AND p.record_fingerprint = a.record_fingerprint
                     AND p.repo_base_sha = a.repo_base_sha
                     AND p.repo_head_sha = a.repo_head_sha
                     AND e.comment_index = a.comment_index
                     AND e.title = a.comment_title
               )""",
            (version,),
        ).fetchone()[0]
        if weak_keys is None:
            rows = conn.execute(
                """SELECT a.verdict, COUNT(*) FROM adjudications a
                   WHERE a.version = ? AND EXISTS (
                       SELECT 1 FROM prs p
                       JOIN engine_comments e
                         ON e.version = p.version AND e.repo = p.repo
                        AND e.number = p.number
                       WHERE p.version = a.version AND p.repo = a.repo
                         AND p.number = a.number
                         AND p.record_fingerprint = a.record_fingerprint
                         AND p.repo_base_sha = a.repo_base_sha
                         AND p.repo_head_sha = a.repo_head_sha
                         AND e.comment_index = a.comment_index
                         AND e.title = a.comment_title
                   ) GROUP BY a.verdict""",
                (version,),
            ).fetchall()
        else:
            effective_unmatched = (
                "(e.matched = 0 OR (e.matched = 1 AND m.verdict IN ('different', 'ambiguous')))"
                if include_audited_false_matches
                else "e.matched = 0"
            )
            joined = conn.execute(
                """SELECT a.repo, a.number, a.verdict
                   FROM adjudications a
                   JOIN prs p
                     ON p.version = a.version AND p.repo = a.repo
                    AND p.number = a.number
                    AND a.record_fingerprint = p.record_fingerprint
                    AND a.repo_base_sha = p.repo_base_sha
                    AND a.repo_head_sha = p.repo_head_sha
                   JOIN engine_comments e
                     ON e.version = a.version AND e.repo = a.repo
                    AND e.number = a.number
                    AND e.title = a.comment_title
                    AND a.comment_index = e.comment_index
                   LEFT JOIN match_adjudications m
                     ON m.version = e.version AND m.repo = e.repo
                    AND m.number = e.number
                    AND m.record_fingerprint = a.record_fingerprint
                    AND m.comment_index = e.comment_index
                   WHERE a.version = ?
                     AND a.record_fingerprint IS NOT NULL
                     AND a.comment_index IS NOT NULL
                     AND """ + effective_unmatched,
                (version,),
            ).fetchall()
            counts: dict[str, int] = {}
            for repo, number, verdict in joined:
                if (repo, number) in weak_keys:
                    counts[verdict] = counts.get(verdict, 0) + 1
            rows = list(counts.items())
    finally:
        conn.close()
    if not rows and not unverified_total:
        return {}
    counts = dict(rows)
    total = sum(counts.values())
    return {
        "total": total,
        "tp": counts.get("tp", 0),
        "hedge": counts.get("hedge", 0),
        "noise": counts.get("noise", 0),
        "noise_rate": counts.get("noise", 0) / total if total else None,
        "hedge_rate": counts.get("hedge", 0) / total if total else None,
        "tp_rate": counts.get("tp", 0) / total if total else None,
        "unverified_total": unverified_total,
    }


# ── Week-1 gates (.hermes/plans/gaps-and-plan.md — the spec) ──────────
#
# Frozen baselines: the weak set posts 102 comments (42 PRs) and the
# strong set's human-matched precision is 0.809. Gate 1's noise bar is
# not a constant: it is gate 2's requirement restated on the run's own
# matched/posted mix (see gates() below), so the two gates cannot
# contradict.
GATE_TP_MIN = 0.85                    # true-precision bar (gate 2)
GATE_WEAK_RECALL_MIN = 0.02           # interim weak-set go/no-go
GATE_WEAKA_PRS_MIN = 25               # of the 42 weak-A PRs that post
GATE_WEAK_COMMENTS_MIN = 60           # of the baseline 102 weak-set comments
GATE_STRONG_PRECISION_MIN = 182 / 225  # the strong set's own frozen
# baseline, exact (0.8089 — not
# the rounded 0.809, which would
# false-fail on float boundary)
FINAL_TRUE_PRECISION_MIN = 0.90
FINAL_CORPUS_RECALL_MIN = 0.15
FINAL_BLIND_NOISE_MAX = 0.10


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
    adjudication — a partial sample cannot manufacture a pass by
    extrapolation), and gate 5 needs every strong-set PR to have an `ok` record under
    the same version (a partial run can inflate precision by excluding
    unscored comments from its denominator). Reporting precision 0.000
    there would claim a regression that was never measured. The set-scoped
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
    conn = connect_readonly(db_path)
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
    match_audit = matched_audit_summary(db_path, version)
    match_audit_complete = match_audit["complete"]
    verified_matched_by_pr = match_audit["same_by_pr"]
    strong_scored = len(strong & set(posted_by_pr))
    weak_prs = [posted_by_pr.get(k, (0, 0)) for k in weak]
    strong_prs = [posted_by_pr.get(k, (0, 0)) for k in strong]
    posted = sum(e for e, _ in weak_prs)
    mechanical_matched = sum(m for _, m in weak_prs)
    matched = (
        sum(verified_matched_by_pr.get(key, 0) for key in weak)
        if match_audit_complete
        else None
    )
    unmatched = posted - matched if matched is not None else None
    weaka_posted = sum(1 for k in weaka
                       if posted_by_pr.get(k, (0, 0))[0] > 0)
    strong_e = sum(e for e, _ in strong_prs)
    strong_m = (
        sum(verified_matched_by_pr.get(key, 0) for key in strong)
        if match_audit_complete
        else None
    )
    # None, not 0.0, when no strong-set PR was scored under this
    # version — a mid-protocol check must not read as a measured
    # 0.000 regression.
    strong_prec = (
        strong_m / strong_e
        if strong_m is not None and strong_e and strong_scored == len(strong)
        else None
    )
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
    weak_verified_gt = (
        sum(verified_matched_by_pr.get(key, 0) for key in weak)
        if match_audit_complete
        else None
    )
    weak_recall = (
        weak_verified_gt / weak_gt
        if weak_verified_gt is not None and weak_gt and weak_scored == len(weak)
        else None
    )

    # The gate rates are denominated in the weak set's *unmatched*
    # engine comments, adjudicated exhaustively (the standing
    # protocol). Scoped so a stray verdict on a matched or strong-set
    # comment cannot move them, and gated on full coverage so a
    # partial sample cannot manufacture a pass by extrapolation.
    adj = adjudication_summary(
        db_path,
        version,
        weak_keys=weak,
        include_audited_false_matches=match_audit_complete,
    )
    adj_total = adj.get("total", 0)
    tp_n, noise_n = adj.get("tp", 0), adj.get("noise", 0)
    full_coverage = (
        match_audit_complete
        and matched is not None
        and weak_scored == len(weak)
        and unmatched is not None
        and (
            (unmatched == 0 and adj_total == 0)
            or (unmatched > 0 and adj_total == unmatched)
        )
        and adj.get("unverified_total", 0) == 0
    )
    if full_coverage:
        assert matched is not None and unmatched is not None
        noise = noise_n / adj_total if adj_total else 0.0
        true_prec = (matched + tp_n) / posted if posted else None
        # Gate 1's bar is gate 2's requirement restated as a noise
        # rate: noise <= 1 - max(0, 0.85*posted - matched)/unmatched.
        # Derived per-run because a hardcoded bar (the baseline's
        # 0.1611) contradicts gate 2 at any other matched/posted mix —
        # posted=60, matched=7 admits noise up to 16.98% while gate 2
        # still passes, so a hardcoded bar fails runs gate 2 accepts.
        r = max(0, 85 * posted - 100 * matched)
        noise_max = (
            (100 * unmatched - r) / (100 * unmatched)
            if unmatched
            else 0.0
        )
        # Exact integer comparisons: the float forms land one ulp low
        # at exact boundaries — posted=300, matched=11, tp=244 of 289
        # is exactly at the 0.85 bar but computes
        # 0.8499999999999999 and would false-FAIL. In this form
        # gate-2-pass implies gate-1-pass by construction.
        gate1_ok = 100 * noise_n <= 100 * unmatched - r
        gate2_ok = 100 * (matched + tp_n) >= 85 * posted if posted else None
    else:
        noise = true_prec = noise_max = None
        gate1_ok = gate2_ok = None

    def gate(name, measured, threshold, ok):
        return {"gate": name, "measured": measured,
                "threshold": threshold, "pass": ok}

    return {
        "weak_posted": posted,
        "weak_matched": matched,
        "weak_mechanical_matched": mechanical_matched,
        "weak_mechanical_unmatched": posted - mechanical_matched,
        "weak_unmatched": unmatched,
        "weaka_prs_posting": weaka_posted,
        "strong_precision": strong_prec,
        "strong_mechanical_precision": (
            sum(m for _, m in strong_prs) / strong_e if strong_e else None
        ),
        "strong_posted": strong_e,
        "strong_scored": strong_scored,
        "strong_total": len(strong),
        "adjudicated": adj.get("total", 0),
        "unverified_adjudications": adj.get("unverified_total", 0),
        "weak_recall": weak_recall,
        "weak_scored": weak_scored,
        "weak_total": len(weak),
        "matched_audit_complete": match_audit_complete,
        "matched_audit_expected": match_audit["expected"],
        "matched_audit_audited": match_audit["audited"],
        "rows": [
            gate(
                "matched-pair audit coverage",
                match_audit["audited"],
                match_audit["expected"],
                True if match_audit_complete else None,
            ),
            gate(
                "weak-set recall >= 0.02",
                weak_recall,
                GATE_WEAK_RECALL_MIN,
                (
                    100 * weak_verified_gt
                    >= int(GATE_WEAK_RECALL_MIN * 100) * weak_gt
                    if weak_recall is not None and weak_verified_gt is not None
                    else None
                ),
            ),
            gate("noise <= live bar (implied by gate 2)", noise, noise_max, gate1_ok),
            gate("true precision >= 0.85", true_prec, GATE_TP_MIN, gate2_ok),
            gate(
                "weak-A PRs posting >= 25",
                weaka_posted,
                GATE_WEAKA_PRS_MIN,
                weaka_posted >= GATE_WEAKA_PRS_MIN,
            ),
            gate(
                "weak-set comments >= 60",
                posted,
                GATE_WEAK_COMMENTS_MIN,
                posted >= GATE_WEAK_COMMENTS_MIN,
            ),
            gate(
                "strong-set precision >= 0.809",
                strong_prec,
                GATE_STRONG_PRECISION_MIN,
                (
                    (strong_prec >= GATE_STRONG_PRECISION_MIN)
                    if strong_prec is not None
                    else None
                ),
            ),
        ],
    }


def week35_preflight(
    db_path: str | Path,
    *,
    prompt_version: str,
    context_version: str,
    prompt_results: str | Path,
    context_results: str | Path,
    manifest_path: str | Path,
    sets_dir: str | Path,
    selected_arm: str,
    expected_model: str,
    expected_provider: str,
    expected_experiment_id: str,
    expected_cap_usd: str,
) -> int:
    """Permit Week-4 spend only from complete, passing Week-3.5 evidence.

    Return 0 only when both arms are evaluable and the selected arm passes
    every interim gate. Return 2 for evaluable results with no eligible arm,
    and 3 for missing, stale, or otherwise unevaluable evidence.
    """
    if selected_arm not in {"prompt", "context"}:
        print("UNEVALUABLE: selected arm must be prompt or context", file=sys.stderr)
        return 3
    try:
        from .benchmark import validate_serving_identity

        prompt_path = Path(prompt_results)
        context_path = Path(context_results)
        if validate_serving_identity(
            [prompt_path, context_path], manifest_path
        ) != 0:
            print("UNEVALUABLE: Week-3.5 serving identity or manifest is invalid", file=sys.stderr)
            return 3

        arm_rows = []
        for arm, version, path, expected_context in (
            ("prompt", prompt_version, prompt_path, False),
            ("context", context_version, context_path, True),
        ):
            records = [
                json.loads(line)
                for line in path.read_text().splitlines()
                if line.strip()
            ]
            keys = set()
            fingerprints = {}
            for record in records:
                key = (record["repo"], record["number"])
                if key in keys:
                    print(f"UNEVALUABLE: duplicate PR in {arm} results: {key}", file=sys.stderr)
                    return 3
                keys.add(key)
                run_identity = record.get("benchmark_run") or {}
                attestation = record.get("spend_attestation") or {}
                experiment_spend = attestation.get("experiment_spend") or {}
                if (
                    run_identity.get("run_tag") != version
                    or run_identity.get("repo_context") is not expected_context
                    or attestation.get("served_model") != expected_model
                    or attestation.get("provider") != expected_provider
                    or attestation.get("experiment_id") != expected_experiment_id
                    or experiment_spend.get("limit_usd") != expected_cap_usd
                ):
                    print(
                        f"UNEVALUABLE: {arm} artifact does not match its pinned run identity",
                        file=sys.stderr,
                    )
                    return 3
                fingerprints[key] = (
                    record_fingerprint(record),
                    record.get("status"),
                    record.get("repo_base_sha"),
                    record.get("repo_head_sha"),
                )

            conn = connect_readonly(db_path)
            try:
                stored = {
                    (repo, number): (fingerprint, status, base_sha, head_sha)
                    for repo, number, fingerprint, status, base_sha, head_sha in conn.execute(
                        "SELECT repo, number, record_fingerprint, status, "
                        "repo_base_sha, repo_head_sha FROM prs WHERE version = ?",
                        (version,),
                    )
                }
            finally:
                conn.close()
            if not records or fingerprints != stored:
                print(
                    f"UNEVALUABLE: stored version {version!r} does not exactly match {path}",
                    file=sys.stderr,
                )
                return 3
            arm_rows.append((arm, gates(db_path, version, sets_dir)))

    except (OSError, ValueError, KeyError, json.JSONDecodeError, sqlite3.Error) as exc:
        print(f"UNEVALUABLE: Week-3.5 preflight failed: {exc}", file=sys.stderr)
        return 3

    evaluable = {
        arm: all(row["pass"] is not None for row in report["rows"])
        for arm, report in arm_rows
    }
    passing = {
        arm: evaluable[arm] and all(row["pass"] is True for row in report["rows"])
        for arm, report in arm_rows
    }
    for arm in ("prompt", "context"):
        print(
            f"Week-3.5 {arm}: "
            f"{'evaluable' if evaluable[arm] else 'unevaluable'}, "
            f"{'passes' if passing[arm] else 'does not pass'} every interim gate"
        )
    if not all(evaluable.values()):
        print("UNEVALUABLE: both Week-3.5 arms must be evaluable", file=sys.stderr)
        return 3
    if not any(passing.values()):
        print("NO_PASS: neither Week-3.5 arm passes every interim gate", file=sys.stderr)
        return 2
    if not passing[selected_arm]:
        print(f"NO_PASS: selected {selected_arm} arm did not pass", file=sys.stderr)
        return 2
    print(f"Week-4 preflight READY: selected {selected_arm} arm passed")
    return 0


def final_goals(
    db_path: str | Path,
    version: str,
    manifest_path: str | Path,
    *,
    corpus_identity_path: str | Path,
) -> dict:
    """Evaluate final goals only for the exact approved corpus keyset."""
    manifest = []
    for line_number, line in enumerate(Path(manifest_path).read_text().splitlines(), 1):
        if not line.strip():
            continue
        entry = json.loads(line)
        if not isinstance(entry, dict):
            raise ValueError(f"manifest line {line_number} must be a JSON object")
        repo, number = entry.get("repo"), entry.get("number")
        base_sha, head_sha = entry.get("base_sha"), entry.get("head_sha")
        if (
            not isinstance(repo, str)
            or not repo.strip()
            or repo != repo.strip()
            or isinstance(number, bool)
            or not isinstance(number, int)
            or number <= 0
            or not isinstance(base_sha, str)
            or not _SHA_RE.fullmatch(base_sha)
            or not isinstance(head_sha, str)
            or not _SHA_RE.fullmatch(head_sha)
        ):
            raise ValueError(
                f"manifest line {line_number} requires repo, positive PR number, "
                "and exact base/head SHAs"
            )
        manifest.append((repo, number, base_sha, head_sha))
    keys = {(repo, number) for repo, number, _, _ in manifest}
    if not manifest or len(keys) != len(manifest):
        raise ValueError("final-goal manifest must be non-empty and have unique PR keys")
    expected_identity = None
    identity_error = None
    try:
        expected_identity = load_corpus_identity(corpus_identity_path)
        validate_corpus_identity(keys, corpus_identity_path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        identity_error = str(exc)
    identity_valid = identity_error is None
    refs = {
        (repo, number): (base_sha, head_sha)
        for repo, number, base_sha, head_sha in manifest
    }

    conn = connect_readonly(db_path)
    try:
        rows = conn.execute(
            """SELECT repo, number, status, engine_comments, gt_issues,
                      repo_base_sha, repo_head_sha
               FROM prs WHERE version = ?""",
            (version,),
        ).fetchall()
    finally:
        conn.close()
    stored_keys = {(row[0], row[1]) for row in rows}
    bad_status = [(row[0], row[1], row[2]) for row in rows if row[2] != "ok"]
    ref_mismatches = [
        (row[0], row[1])
        for row in rows
        if (row[0], row[1]) in refs and (row[5], row[6]) != refs[(row[0], row[1])]
    ]
    coverage_complete = (
        identity_valid
        and stored_keys == keys
        and not bad_status
        and not ref_mismatches
    )
    missing = sorted(keys - stored_keys)
    unexpected = sorted(stored_keys - keys)
    match_audit = matched_audit_summary(db_path, version)
    same_count = sum(match_audit["same_by_pr"].get(key, 0) for key in keys)
    engine_count = sum((row[3] or 0) for row in rows if (row[0], row[1]) in keys)
    gt_count = sum((row[4] or 0) for row in rows if (row[0], row[1]) in keys)
    unmatched = engine_count - same_count if match_audit["complete"] else None
    adjudications = adjudication_summary(
        db_path,
        version,
        weak_keys=keys,
        include_audited_false_matches=match_audit["complete"],
    )
    blind_complete = (
        coverage_complete
        and match_audit["complete"]
        and unmatched is not None
        and adjudications.get("total", 0) == unmatched
        and adjudications.get("unverified_total", 0) == 0
    )
    precision = (
        (same_count + adjudications.get("tp", 0)) / engine_count
        if coverage_complete and blind_complete and engine_count
        else None
    )
    recall = (
        same_count / gt_count
        if coverage_complete and match_audit["complete"] and gt_count
        else None
    )
    noise_rate = None
    if blind_complete and unmatched is not None:
        noise_rate = (
            adjudications.get("noise", 0) / unmatched if unmatched else 0.0
        )

    def goal(name, measured, threshold, passed):
        return {
            "gate": name,
            "measured": measured,
            "threshold": threshold,
            "pass": passed,
        }

    precision_pass = (
        100 * (same_count + adjudications.get("tp", 0))
        >= int(FINAL_TRUE_PRECISION_MIN * 100) * engine_count
        if precision is not None
        else None
    )
    recall_pass = (
        100 * same_count >= int(FINAL_CORPUS_RECALL_MIN * 100) * gt_count
        if recall is not None
        else None
    )
    noise_n = adjudications.get("noise", 0)
    noise_pass = (
        unmatched == 0 or 10 * noise_n < unmatched
        if noise_rate is not None and unmatched is not None
        else None
    )
    rows_out = [
        goal(
            "final true precision >= 0.90",
            precision,
            FINAL_TRUE_PRECISION_MIN,
            precision_pass,
        ),
        goal(
            "final corpus recall >= 0.15",
            recall,
            FINAL_CORPUS_RECALL_MIN,
            recall_pass,
        ),
        goal(
            "final blind-adjudicated noise < 0.10",
            noise_rate,
            FINAL_BLIND_NOISE_MAX,
            noise_pass,
        ),
    ]
    status = (
        "unevaluable"
        if any(row["pass"] is None for row in rows_out)
        else "met"
        if all(row["pass"] is True for row in rows_out)
        else "not_met"
    )
    return {
        "status": status,
        "manifest_identity_valid": identity_valid,
        "manifest_identity_error": identity_error,
        "manifest_identity": expected_identity,
        "population_total": len(keys),
        "records_stored": len(stored_keys),
        "missing_records": missing,
        "unexpected_records": unexpected,
        "bad_status": bad_status,
        "source_ref_mismatches": ref_mismatches,
        "matched_audit_complete": match_audit["complete"],
        "matched_audit_expected": match_audit["expected"],
        "matched_audit_verdicts": match_audit["audited"],
        "engine_comments": engine_count,
        "verified_same_pairs": same_count,
        "unmatched_comments": unmatched,
        "adjudicated_comments": adjudications.get("total", 0),
        "unverified_adjudications": adjudications.get("unverified_total", 0),
        "true_precision": precision,
        "corpus_recall": recall,
        "noise_rate": noise_rate,
        "rows": rows_out,
    }


def versions(db_path: str | Path) -> list[tuple]:
    if not Path(db_path).expanduser().is_file():
        return []
    conn = connect_readonly(db_path)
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
          f"matcher-positive {agg['matched']}  "
          f"mechanical precision {agg['precision']:.3f}")
    print(f"  human comments {agg['gt_issues']}  "
          f"matcher-positive issues {agg['matched_gt']}  "
          f"mechanical recall {agg['recall']:.3f}")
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

    p_match = sub.add_parser(
        "ingest-match-adjudications",
        help="load exact matched-pair correspondence audit verdicts",
    )
    p_match.add_argument("verdicts")
    p_match.add_argument("--version", required=True)

    p_sum = sub.add_parser("adjudications",
                           help="TP/hedge/noise rates for a version")
    p_sum.add_argument("--version", required=True)

    p_gate = sub.add_parser("gates",
                            help="compute the Week-1 gates for a version")
    p_gate.add_argument("--version", required=True)
    p_gate.add_argument("--sets", default="eval/sets",
                        help="iteration sets directory")

    p_preflight = sub.add_parser(
        "week35-preflight",
        help="require complete Week-3.5 evidence and a passing selected arm before Week 4",
    )
    p_preflight.add_argument("--prompt-version", required=True)
    p_preflight.add_argument("--context-version", required=True)
    p_preflight.add_argument("--prompt-results", required=True)
    p_preflight.add_argument("--context-results", required=True)
    p_preflight.add_argument("--manifest", required=True)
    p_preflight.add_argument("--sets", default="eval/sets")
    p_preflight.add_argument("--selected-arm", choices=("prompt", "context"), required=True)
    p_preflight.add_argument("--expected-model", required=True)
    p_preflight.add_argument("--expected-provider", required=True)
    p_preflight.add_argument("--expected-experiment-id", required=True)
    p_preflight.add_argument("--expected-cap-usd", required=True)

    p_goals = sub.add_parser(
        "goals",
        help="evaluate final precision/recall/noise goals over a complete pinned population",
    )
    p_goals.add_argument("--version", required=True)
    p_goals.add_argument("--manifest", required=True,
                         help="complete full-population manifest with pinned base/head SHAs")
    p_goals.add_argument(
        "--corpus-identity",
        required=True,
        help="version-controlled expected keyset identity for the full corpus",
    )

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
    if args.cmd == "ingest-match-adjudications":
        n = ingest_match_adjudications(args.verdicts, args.version, args.db)
        print(f"ingested {n} matched-pair audits from {args.verdicts} "
              f"as version '{args.version}' into {args.db}")
        return 0
    if args.cmd == "adjudications":
        summary = adjudication_summary(args.db, args.version)
        if not summary:
            print(f"no adjudication verdicts for version '{args.version}'")
            return 1
        unverified = summary.get("unverified_total", 0)
        if not summary.get("total", 0):
            print(f"no verified adjudication verdicts for version '{args.version}'")
            if unverified:
                print(
                    f"  {unverified} legacy verdict(s) lack source identity and "
                    "were excluded; re-ingest and re-adjudicate"
                )
            return 1
        print(f"adjudications for '{args.version}': {summary['total']} verdicts")
        print(f"  tp    {summary['tp']:4d}  ({summary['tp_rate']:.1%})")
        print(f"  hedge {summary['hedge']:4d}  ({summary['hedge_rate']:.1%})")
        print(f"  noise {summary['noise']:4d}  ({summary['noise_rate']:.1%})")
        if unverified:
            print(
                f"  {unverified} legacy verdict(s) lack source identity and "
                "were excluded; re-ingest and re-adjudicate"
            )
        return 0
    if args.cmd == "goals":
        report = final_goals(
            args.db,
            args.version,
            args.manifest,
            corpus_identity_path=args.corpus_identity,
        )
        identity = "verified" if report["manifest_identity_valid"] else "mismatch"
        print(
            f"final goals for '{args.version}': {report['status']} "
            f"(population {report['records_stored']}/{report['population_total']}; "
            f"corpus identity {identity}; "
            f"matched-pair audit {report['matched_audit_verdicts']}/"
            f"{report['matched_audit_expected']}; "
            f"blind verdicts {report['adjudicated_comments']}/"
            f"{report['unmatched_comments']})"
        )
        if report["manifest_identity_error"]:
            print(f"  manifest identity: {report['manifest_identity_error']}", file=sys.stderr)
        for row in report["rows"]:
            mark = {True: "PASS", False: "FAIL", None: "n/a"}[row["pass"]]
            measured = (
                f"{row['measured']:.3f}"
                if isinstance(row["measured"], float)
                else "n/a"
            )
            print(f"  [{mark:>4s}] {row['gate']}: {measured} "
                  f"(bar {row['threshold']:.2f})")
        return 0 if report["status"] == "met" else 1
    if args.cmd == "week35-preflight":
        return week35_preflight(
            args.db,
            prompt_version=args.prompt_version,
            context_version=args.context_version,
            prompt_results=args.prompt_results,
            context_results=args.context_results,
            manifest_path=args.manifest,
            sets_dir=args.sets,
            selected_arm=args.selected_arm,
            expected_model=args.expected_model,
            expected_provider=args.expected_provider,
            expected_experiment_id=args.expected_experiment_id,
            expected_cap_usd=args.expected_cap_usd,
        )
    if args.cmd == "gates":
        g = gates(args.db, args.version, args.sets)
        if g["weak_recall"] is not None:
            recall = f"{g['weak_recall']:.3f}"
        elif not g["matched_audit_complete"]:
            recall = (
                f"n/a (matched-pair audit {g['matched_audit_audited']}/"
                f"{g['matched_audit_expected']})"
            )
        else:
            recall = f"n/a ({g['weak_scored']}/{g['weak_total']} weak PRs scored)"
        strong_precision = (
            f"{g['strong_precision']:.3f}"
            if g["strong_precision"] is not None
            else (
                f"n/a (matched-pair audit {g['matched_audit_audited']}/"
                f"{g['matched_audit_expected']})"
                if not g["matched_audit_complete"]
                else f"n/a ({g['strong_scored']}/{g['strong_total']} PRs scored)"
            )
        )
        weak_matched = (
            str(g["weak_matched"])
            if g["weak_matched"] is not None
            else f"n/a (mechanical upper bound {g['weak_mechanical_matched']})"
        )
        weak_unmatched = (
            str(g["weak_unmatched"])
            if g["weak_unmatched"] is not None
            else f"n/a (mechanical {g['weak_mechanical_unmatched']})"
        )
        print(
            f"Week 3.5 interim gates for '{args.version}' "
            f"(weak: {g['weak_posted']} posted / {weak_matched} matched / "
            f"{weak_unmatched} unmatched; strong: {g['strong_posted']} "
            f"posted; precision {strong_precision}; "
            f"matched-pair audit: {g['matched_audit_audited']}/"
            f"{g['matched_audit_expected']}; "
            f"{g['adjudicated']} adjudicated; "
            f"weak-A PRs posting: {g['weaka_prs_posting']}; "
            f"weak-set recall: {recall})"
        )
        if g["unverified_adjudications"]:
            print(
                f"  {g['unverified_adjudications']} legacy verdict(s) lack source "
                "identity and are excluded; re-ingest and re-adjudicate"
            )

        def fmt(v):
            return (f"{v:.3f}" if isinstance(v, float)
                    else "n/a" if v is None else str(v))

        for row in g["rows"]:
            mark = {True: "PASS", False: "FAIL", None: "n/a"}[row["pass"]]
            print(f"  [{mark:>4s}] {row['gate']}: "
                  f"{fmt(row['measured'])} (bar {fmt(row['threshold'])})")
        print(
            "  Final corpus goals are separate; evaluate a complete pinned "
            "population with `eval.store goals --manifest ...`."
        )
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
              f"{m_:4d} matcher-positive  mech_prec {m_ / e if e else 0:.3f}  "
              f"mech_recall {mg / g if g else 0:.3f}")
    print("\nby model:")
    for model, prs, e, m_, g, mg in by_model(args.db, args.version):
        print(f"  {model:28s} {prs:4d} PRs  {e:4d} comments  "
              f"{m_:4d} matcher-positive  mech_prec {m_ / e if e else 0:.3f}  "
              f"mech_recall {mg / g if g else 0:.3f}")
    print("\nengine severity mix:")
    for sev, n, m_ in by_severity(args.db, args.version):
        print(f"  {sev:8s} {n:4d}  matched {m_:4d}  ({m_ / n:.1%})" if n else "")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
