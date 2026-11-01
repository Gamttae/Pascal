"""Exhaustive weak-set adjudication worklist — the standing protocol's producer side.

scripts/adjudicate_sample.py samples unmatched comments for a read; the
gap plan's protocol instead adjudicates EVERY unmatched weak-set comment
exhaustively (gates stay n/a until coverage is complete). This emits
that worklist grouped per PR — a judge fetches each PR's diff once and
adjudices all its comments — packed into shard files sized for one
judge's context, and validates a shard union before ingest: the gates
would catch a dropped row only as an opaque n/a, and never catch a
verdict filed on a comment outside the population.

    unset PYTHONPATH
    .venv/bin/python scripts/adjudicate_worklist.py worklist \
        --results data/iterations/week1-results.jsonl --sets eval/sets \
        --out-dir <dir> --shard-size 12
    # judges append {repo, number, record_fingerprint, comment_index, title,
    # verdict, evidence} JSONL rows; the fingerprint binds verdicts to this
    # exact scored PR record, so old shard files cannot certify a changed run.
    .venv/bin/python scripts/adjudicate_worklist.py validate \
        --out-dir <dir> --results <current-results.jsonl> \
        --sets eval/sets --verdicts <dir>/shard-*-verdicts.jsonl

`worklist` writes <dir>/worklist.jsonl (one row per PR) plus
<dir>/shard-NN.jsonl cut on PR boundaries; `validate` checks the union
of the verdicts files covers every worklist comment exactly once, with
a legal verdict and non-empty evidence, and rejects rows the worklist
does not know — all with the offending keys listed, never a bare count.
Matched outputs are identified by the full stored comment and multiplicity;
unmatched duplicate titles fail closed because the verdict store keys by title.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from eval.comment_match import (  # noqa: E402
    comment_match_flags,
    comment_match_pairs,
    record_fingerprint,
)

VERDICTS = ("tp", "hedge", "noise")
_SHA_RE = re.compile(r"^(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})$")


def _weak_keys(sets_dir: Path) -> list[tuple[str, int]]:
    rows = [
        json.loads(line)
        for line in (sets_dir / "weak.jsonl").read_text().splitlines()
        if line.strip()
    ]
    return [(e["repo"], e["number"]) for e in rows]


def _audit_set_keys(sets_dir: Path) -> list[tuple[str, int, str]]:
    rows = []
    seen = set()
    for name in ("weak", "strong"):
        entries = [
            json.loads(line)
            for line in (sets_dir / f"{name}.jsonl").read_text().splitlines()
            if line.strip()
        ]
        for entry in entries:
            key = (entry["repo"], entry["number"])
            if key in seen:
                raise SystemExit(
                    f"matched-audit sets overlap or duplicate PR {key[0]}#{key[1]}"
                )
            seen.add(key)
            rows.append((key[0], key[1], name))
    return rows


def _load_results(path: Path) -> dict[tuple[str, int], dict]:
    recs = {}
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        recs[(r["repo"], r["number"])] = r
    return recs


def build_worklist(
    results: Path,
    sets_dir: Path,
    matched_audit_path: Path | None = None,
    *,
    all_records: bool = False,
) -> list[dict]:
    """One row per selected PR: its unmatched engine comments, order kept.

    Hard-fails on a weak PR without a scored record — a worklist that
    silently skips a PR converts the protocol's exhaustive adjudication
    into a partial one the gates report as n/a with no hint of why.
    """
    recs = _load_results(results)
    audited_pairs = {}
    if matched_audit_path is not None:
        matched_worklist = build_match_audit_worklist(
            results, sets_dir, all_records=all_records
        )
        audit_verdicts = [
            json.loads(line)
            for line in matched_audit_path.read_text().splitlines()
            if line.strip()
        ]
        errors = validate_match_audit(matched_worklist, audit_verdicts)
        if errors:
            raise SystemExit(
                "matched-pair audit is incomplete or stale: " + "; ".join(errors[:5])
            )
        audited_pairs = {
            (row["repo"], row["number"], row["record_fingerprint"], pair["comment_index"]): verdict
            for row in matched_worklist
            for pair in row["pairs"]
            for verdict in audit_verdicts
            if verdict.get("repo") == row["repo"]
            and verdict.get("number") == row["number"]
            and verdict.get("record_fingerprint") == row["record_fingerprint"]
            and verdict.get("comment_index") == pair["comment_index"]
        }
    out = []
    selected_keys = sorted(recs) if all_records else _weak_keys(sets_dir)
    label = "population" if all_records else "weak"
    for key in selected_keys:
        r = recs.get(key)
        if r is None or r.get("status") != "ok":
            # Allow error PRs with 0 engine comments to be skipped
            if r is not None and r.get("status") == "error" and not r.get("engine_comments"):
                continue
            raise SystemExit(
                f"{label} PR {key[0]}#{key[1]} has no scored 'ok' record in "
                f"{results} (missing or status={r.get('status') if r else 'absent'!r}) "
                "— re-run the benchmark before adjudicating"
            )
        source_refs = (r.get("repo_base_sha"), r.get("repo_head_sha"))
        if any(
            not isinstance(ref, str) or not _SHA_RE.fullmatch(ref)
            for ref in source_refs
        ):
            raise SystemExit(
                f"weak PR {key[0]}#{key[1]} lacks valid base/head SHAs "
                "— re-run the benchmark before adjudicating"
            )
        engine_comments = r.get("engine_comments")
        matched_rows = r.get("matched")
        if not isinstance(engine_comments, list) or not isinstance(matched_rows, list):
            raise SystemExit(
                f"weak PR {key[0]}#{key[1]} lacks exact comment/match records "
                "— re-run the benchmark before adjudicating"
            )
        if any(not isinstance(c, dict) for c in engine_comments) or any(
            not isinstance(m, dict) or not isinstance(m.get("comment"), dict)
            for m in matched_rows
        ):
            raise SystemExit(
                f"weak PR {key[0]}#{key[1]} lacks full comment identity data "
                "— re-run the benchmark before adjudicating"
            )
        try:
            matched_flags = comment_match_flags(engine_comments, matched_rows)
        except ValueError as exc:
            raise SystemExit(
                f"weak PR {key[0]}#{key[1]} has invalid match records ({exc}) "
                "— re-run the benchmark before adjudicating"
            ) from exc
        fingerprint = record_fingerprint(r)
        if matched_audit_path is not None:
            for index, is_matched in enumerate(matched_flags):
                if not is_matched:
                    continue
                audit = audited_pairs.get((key[0], key[1], fingerprint, index))
                if audit is None:
                    raise SystemExit(
                        f"weak PR {key[0]}#{key[1]} matched comment index={index} "
                        "is missing its pair-audit verdict"
                    )
                matched_flags[index] = audit["verdict"] == "same"
        comments = [
            {**comment, "comment_index": index}
            for index, (comment, is_matched) in enumerate(
                zip(engine_comments, matched_flags)
            )
            if not is_matched
        ]
        if any(
            not isinstance(c.get("title"), str) or not c["title"].strip()
            for c in comments
        ):
            raise SystemExit(
                f"weak PR {key[0]}#{key[1]} has an unmatched comment without a title "
                "— re-run the benchmark before adjudicating"
            )
        titles: list[str] = [c["title"] for c in comments]
        duplicate_titles = sorted(
            title for title, count in Counter(titles).items() if count > 1
        )
        if duplicate_titles:
            raise SystemExit(
                f"weak PR {key[0]}#{key[1]} has duplicate unmatched comment title(s) "
                f"{duplicate_titles[:5]!r}; the verdict format requires unique titles"
            )
        if comments:
            out.append(
                {
                    "repo": key[0],
                    "number": key[1],
                    "repo_base_sha": source_refs[0],
                    "repo_head_sha": source_refs[1],
                    "record_fingerprint": fingerprint,
                    "pr_title": r.get("title", ""),
                    "comments": comments,
                }
            )
    return out


def build_match_audit_worklist(
    results: Path, sets_dir: Path, *, all_records: bool = False
) -> list[dict]:
    """Build a separate exact-pair audit for all matcher-positive comments."""
    recs = _load_results(results)
    out = []
    selected = (
        [(repo, number, "population") for repo, number in sorted(recs)]
        if all_records
        else _audit_set_keys(sets_dir)
    )
    for repo, number, set_name in selected:
        key = (repo, number)
        record = recs.get(key)
        if record is None or record.get("status") != "ok":
            # Allow error PRs with 0 engine comments to be skipped
            if record is not None and record.get("status") == "error" and not record.get("engine_comments"):
                continue
            raise SystemExit(
                f"{set_name} PR {repo}#{number} lacks a scored 'ok' record "
                "— complete the benchmark before auditing matches"
            )
        base_sha, head_sha = record.get("repo_base_sha"), record.get("repo_head_sha")
        if any(
            not isinstance(ref, str) or not _SHA_RE.fullmatch(ref)
            for ref in (base_sha, head_sha)
        ):
            raise SystemExit(
                f"{set_name} PR {repo}#{number} lacks valid base/head SHAs "
                "— re-run the benchmark before auditing matches"
            )
        comments = record.get("engine_comments")
        matches = record.get("matched")
        issues = record.get("gt_issues")
        if not isinstance(comments, list) or not isinstance(matches, list) or not isinstance(issues, list):
            raise SystemExit(
                f"{set_name} PR {repo}#{number} lacks full match and ground-truth records"
            )
        issues_by_id = {}
        for issue in issues:
            if not isinstance(issue, dict) or not isinstance(issue.get("id"), str):
                raise SystemExit(f"{set_name} PR {repo}#{number} has an invalid issue record")
            if issue["id"] in issues_by_id:
                raise SystemExit(
                    f"{set_name} PR {repo}#{number} has duplicate ground-truth issue id "
                    f"{issue['id']!r}"
                )
            issues_by_id[issue["id"]] = issue
        try:
            matched_pairs = comment_match_pairs(comments, matches)
        except ValueError as exc:
            raise SystemExit(
                f"{set_name} PR {repo}#{number} has invalid match records ({exc})"
            ) from exc
        pairs = []
        seen_issues = set()
        for comment_index, matched_row in matched_pairs:
            issue_id = matched_row.get("issue_id")
            issue = issues_by_id.get(issue_id)
            if not isinstance(issue_id, str) or issue is None or issue.get("matched") is not True:
                raise SystemExit(
                    f"{set_name} PR {repo}#{number} match index={comment_index} "
                    f"does not identify a matched ground-truth issue"
                )
            if issue_id in seen_issues:
                raise SystemExit(
                    f"{set_name} PR {repo}#{number} matched issue {issue_id!r} more than once"
                )
            seen_issues.add(issue_id)
            pairs.append(
                {
                    "comment_index": comment_index,
                    "issue_id": issue_id,
                    "engine_comment": comments[comment_index],
                    "ground_truth": {
                        name: issue.get(name)
                        for name in ("id", "kind", "severity", "title", "description", "files")
                    },
                }
            )
        if pairs:
            out.append(
                {
                    "repo": repo,
                    "number": number,
                    "set": set_name,
                    "repo_base_sha": base_sha,
                    "repo_head_sha": head_sha,
                    "record_fingerprint": record_fingerprint(record),
                    "pairs": pairs,
                }
            )
    return out


def validate_match_audit(worklist: list[dict], verdict_rows: list[dict]) -> list[str]:
    """Require an exact, source-bound verdict union for matcher-positive pairs."""
    expected = {}
    errors = []
    for row in worklist:
        fingerprint = row.get("record_fingerprint")
        base_sha, head_sha = row.get("repo_base_sha"), row.get("repo_head_sha")
        if not isinstance(fingerprint, str) or not fingerprint:
            errors.append(f"matched-audit row lacks fingerprint on {row['repo']}#{row['number']}")
            continue
        for pair in row.get("pairs", []):
            index, issue_id = pair.get("comment_index"), pair.get("issue_id")
            if isinstance(index, bool) or not isinstance(index, int) or index < 0:
                errors.append(f"invalid matched comment index on {row['repo']}#{row['number']}")
                continue
            key = (row["repo"], row["number"], fingerprint, index)
            if key in expected:
                errors.append(f"duplicate matched-pair identity on {row['repo']}#{row['number']} index={index}")
            expected[key] = (issue_id, base_sha, head_sha)

    seen = Counter()
    for verdict in verdict_rows:
        if not isinstance(verdict, dict):
            errors.append("matched-audit verdict row must be an object")
            continue
        fingerprint = verdict.get("record_fingerprint")
        index = verdict.get("comment_index")
        if (
            not isinstance(fingerprint, str)
            or isinstance(index, bool)
            or not isinstance(index, int)
            or index < 0
        ):
            errors.append(
                f"invalid matched-audit identity on {verdict.get('repo')}#"
                f"{verdict.get('number')}"
            )
            continue
        key = (verdict.get("repo"), verdict.get("number"), fingerprint, index)
        seen[key] += 1
        expected_pair = expected.get(key)
        if expected_pair is None:
            errors.append(f"matched-audit verdict outside worklist: {key[0]}#{key[1]} index={index}")
            continue
        issue_id, base_sha, head_sha = expected_pair
        if verdict.get("issue_id") != issue_id:
            errors.append(f"matched-audit issue id mismatch on {key[0]}#{key[1]} index={index}")
        if verdict.get("repo_base_sha") != base_sha:
            errors.append(f"matched-audit base SHA mismatch on {key[0]}#{key[1]} index={index}")
        if verdict.get("repo_head_sha") != head_sha:
            errors.append(f"matched-audit head SHA mismatch on {key[0]}#{key[1]} index={index}")
        if verdict.get("verdict") not in {"same", "different", "ambiguous"}:
            errors.append(f"matched-audit verdict must be same|different|ambiguous on {key[0]}#{key[1]} index={index}")
        if not str(verdict.get("evidence", "")).strip():
            errors.append(f"empty matched-audit evidence on {key[0]}#{key[1]} index={index}")

    for key in expected:
        if seen[key] == 0:
            errors.append(f"matched pair has no audit verdict: {key[0]}#{key[1]} index={key[3]}")
        elif seen[key] > 1:
            errors.append(f"matched pair judged more than once: {key[0]}#{key[1]} index={key[3]}")
    return errors


def shard(rows: list[dict], size: int) -> list[list[dict]]:
    """Greedy pack on PR boundaries: each shard ≤ size comments, but a
    PR is never split across judges (its diff is fetched once)."""
    shards: list[list[dict]] = []
    cur: list[dict] = []
    n = 0
    for row in rows:
        k = len(row["comments"])
        if cur and n + k > size:
            shards.append(cur)
            cur, n = [], 0
        cur.append(row)
        n += k
    if cur:
        shards.append(cur)
    return shards


def shard_match_audit(rows: list[dict], size: int) -> list[list[dict]]:
    """Pack matched-pair audit rows on PR boundaries."""
    if size <= 0:
        raise ValueError("shard size must be positive")
    shards = []
    current = []
    count = 0
    for row in rows:
        pair_count = len(row["pairs"])
        if current and count + pair_count > size:
            shards.append(current)
            current, count = [], 0
        current.append(row)
        count += pair_count
    if current:
        shards.append(current)
    return shards


def _prepare_fresh_output_dir(path: str | Path) -> Path:
    out_dir = Path(path)
    if out_dir.is_symlink():
        raise FileExistsError(f"refusing symlink worklist output directory: {out_dir}")
    if out_dir.exists() and not out_dir.is_dir():
        raise FileExistsError(f"worklist output path is not a directory: {out_dir}")
    if out_dir.exists() and any(out_dir.iterdir()):
        raise FileExistsError(
            f"refusing stale worklist artifacts; use a fresh output directory: {out_dir}"
        )
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir


@contextmanager
def _open_output_directory(path: Path):
    directory_flag = getattr(os, "O_DIRECTORY", None)
    nofollow = getattr(os, "O_NOFOLLOW", None)
    if directory_flag is None or nofollow is None:
        raise OSError("safe worklist output requires O_DIRECTORY and O_NOFOLLOW")
    fd = os.open(path, os.O_RDONLY | directory_flag | nofollow)
    try:
        yield fd
    finally:
        os.close(fd)


def _write_fresh_text(dir_fd: int, name: str, content: str) -> None:
    """Create one generated artifact without following or replacing a path."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    flags |= getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(name, flags, 0o600, dir_fd=dir_fd)
    with os.fdopen(fd, "w", encoding="utf-8") as output:
        output.write(content)
        output.flush()
        os.fsync(output.fileno())


def validate(worklist: list[dict], verdict_rows: list[dict]) -> list[str]:
    """Errors listing offending keys; empty list = the union is exact."""
    errors: list[str] = []
    expected_titles = {}
    expected_refs = {}
    title_keys = []
    for row in worklist:
        fingerprint = row.get("record_fingerprint")
        if not isinstance(fingerprint, str) or not fingerprint:
            errors.append(
                f"missing record fingerprint on {row['repo']}#{row['number']}"
            )
            continue
        base_sha, head_sha = row.get("repo_base_sha"), row.get("repo_head_sha")
        if not isinstance(base_sha, str) or not _SHA_RE.fullmatch(base_sha):
            errors.append(f"missing or invalid base SHA on {row['repo']}#{row['number']}")
            continue
        if not isinstance(head_sha, str) or not _SHA_RE.fullmatch(head_sha):
            errors.append(f"missing or invalid head SHA on {row['repo']}#{row['number']}")
            continue
        for comment in row.get("comments", []):
            index = comment.get("comment_index")
            if isinstance(index, bool) or not isinstance(index, int) or index < 0:
                errors.append(
                    f"invalid comment_index on {row['repo']}#{row['number']} "
                    f"{comment.get('title')!r}"
                )
                continue
            key = (row["repo"], row["number"], fingerprint, index)
            if key in expected_titles:
                errors.append(
                    f"duplicate comment identity in worklist: "
                    f"{row['repo']}#{row['number']} index={index} "
                    f"{comment.get('title')!r}"
                )
            expected_titles[key] = comment.get("title")
            expected_refs[key] = (base_sha, head_sha)
            title_keys.append((row["repo"], row["number"], comment.get("title")))

    duplicate_titles = sorted(
        key for key, count in Counter(title_keys).items() if count > 1
    )
    if duplicate_titles:
        errors.append(
            f"{len(duplicate_titles)} duplicate title identity(s) in worklist: "
            + ", ".join(
                f"{repo}#{number} {title!r}"
                for repo, number, title in duplicate_titles[:5]
            )
        )

    valid_verdicts = []
    for verdict in verdict_rows:
        fingerprint = verdict.get("record_fingerprint")
        index = verdict.get("comment_index")
        if not isinstance(fingerprint, str) or not fingerprint:
            errors.append(
                f"verdict lacks a record fingerprint on {verdict['repo']}#"
                f"{verdict['number']} {verdict.get('title')!r}"
            )
            continue
        if isinstance(index, bool) or not isinstance(index, int) or index < 0:
            errors.append(
                f"verdict has an invalid comment_index on {verdict['repo']}#"
                f"{verdict['number']} {verdict.get('title')!r}"
            )
            continue
        key = (verdict["repo"], verdict["number"], fingerprint, index)
        valid_verdicts.append((key, verdict))

    keys = [key for key, _ in valid_verdicts]
    expected = set(expected_titles)
    dupes = sorted(key for key, count in Counter(keys).items() if count > 1)
    if dupes:
        errors.append(
            f"{len(dupes)} comment(s) judged more than once: "
            + ", ".join(
                f"{key[0]}#{key[1]} index={key[3]} "
                f"{expected_titles.get(key)!r} (record {key[2][:12]})"
                for key in dupes[:5]
            )
        )
    unknown = [key for key in keys if key not in expected]
    if unknown:
        unknown_keys = {key for key in unknown}
        errors.append(
            f"{len(unknown)} verdict(s) on comments outside the worklist: "
            + ", ".join(
                f"{verdict['repo']}#{verdict['number']} index={verdict['comment_index']} "
                f"{verdict.get('title')!r} (record {verdict['record_fingerprint'][:12]})"
                for key, verdict in valid_verdicts
                if key in unknown_keys
            )
        )
    missing = sorted(expected - set(keys))
    if missing:
        errors.append(
            f"{len(missing)} worklist comment(s) with no verdict: "
            + ", ".join(
                f"{key[0]}#{key[1]} index={key[3]} {expected_titles[key]!r} "
                f"(record {key[2][:12]})"
                for key in missing[:5]
            )
        )
    for key, v in valid_verdicts:
        if key in expected_titles and v.get("title") != expected_titles[key]:
            errors.append(
                f"verdict title does not match worklist identity on "
                f"{v['repo']}#{v['number']} index={v['comment_index']}: "
                f"{expected_titles[key]!r} (wl) vs {v.get('title')!r} (v)"
            )
        if key in expected_refs:
            base_sha, head_sha = expected_refs[key]
            if v.get("repo_base_sha") != base_sha:
                errors.append(
                    f"verdict base SHA does not match worklist on "
                    f"{v['repo']}#{v['number']} index={v['comment_index']}"
                )
            if v.get("repo_head_sha") != head_sha:
                errors.append(
                    f"verdict head SHA does not match worklist on "
                    f"{v['repo']}#{v['number']} index={v['comment_index']}"
                )
        if v.get("verdict") not in VERDICTS:
            errors.append(
                f"verdict must be tp|hedge|noise, got "
                f"{v.get('verdict')!r} on {v['repo']}#{v['number']} "
                f"{v['title']!r}"
            )
        if not str(v.get("evidence", "")).strip():
            errors.append(
                f"empty evidence on {v['repo']}#{v['number']} " f"{v['title']!r}"
            )
    return errors


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_wl = sub.add_parser("worklist", help="emit the exhaustive worklist")
    p_wl.add_argument("--results", required=True)
    p_wl.add_argument("--sets", default="eval/sets")
    p_wl.add_argument("--out-dir", required=True)
    p_wl.add_argument("--shard-size", type=int, default=12)
    p_wl.add_argument(
        "--all-records", action="store_true",
        help="adjudicate the complete scored population instead of the fixed sets",
    )
    p_wl.add_argument(
        "--matched-audit-verdicts",
        help="pair-audit verdict JSONL; different/ambiguous matches join the blind worklist",
    )

    p_vl = sub.add_parser("validate", help="check a verdict union for exact coverage")
    p_vl.add_argument(
        "--out-dir", required=True, help="the worklist command's output dir"
    )
    p_vl.add_argument(
        "--results", required=True, help="the current scored results JSONL"
    )
    p_vl.add_argument("--sets", default="eval/sets")
    p_vl.add_argument("--matched-audit-verdicts")
    p_vl.add_argument("--all-records", action="store_true")
    p_vl.add_argument(
        "--verdicts",
        nargs="+",
        required=True,
        help="verdict JSONL files (the shard union)",
    )

    p_mwl = sub.add_parser(
        "matched-worklist", help="emit the separate matched-pair audit worklist"
    )
    p_mwl.add_argument("--results", required=True)
    p_mwl.add_argument("--sets", default="eval/sets")
    p_mwl.add_argument("--out-dir", required=True)
    p_mwl.add_argument("--shard-size", type=int, default=12)
    p_mwl.add_argument("--all-records", action="store_true")

    p_mvl = sub.add_parser(
        "validate-matched", help="validate exact matched-pair audit coverage"
    )
    p_mvl.add_argument("--out-dir", required=True)
    p_mvl.add_argument("--results", required=True)
    p_mvl.add_argument("--sets", default="eval/sets")
    p_mvl.add_argument("--verdicts", nargs="+", required=True)
    p_mvl.add_argument("--all-records", action="store_true")
    args = ap.parse_args(argv)

    if args.cmd == "worklist":
        rows = build_worklist(
            Path(args.results),
            Path(args.sets),
            Path(args.matched_audit_verdicts) if args.matched_audit_verdicts else None,
            all_records=args.all_records,
        )
        out_dir = _prepare_fresh_output_dir(args.out_dir)
        shards_ = shard(rows, args.shard_size)
        with _open_output_directory(out_dir) as out_fd:
            _write_fresh_text(
                out_fd, "worklist.jsonl", "".join(json.dumps(r) + "\n" for r in rows)
            )
            for i, sh in enumerate(shards_, 1):
                _write_fresh_text(
                    out_fd,
                    f"shard-{i:02d}.jsonl",
                    "".join(json.dumps(r) + "\n" for r in sh),
                )
        n = sum(len(r["comments"]) for r in rows)
        print(
            f"worklist: {len(rows)} PRs, {n} unmatched comments, "
            f"{len(shards_)} shards -> {out_dir}"
        )
        return 0

    if args.cmd == "matched-worklist":
        rows = build_match_audit_worklist(
            Path(args.results), Path(args.sets), all_records=args.all_records
        )
        out_dir = _prepare_fresh_output_dir(args.out_dir)
        shards_ = shard_match_audit(rows, args.shard_size)
        with _open_output_directory(out_dir) as out_fd:
            _write_fresh_text(
                out_fd, "worklist.jsonl", "".join(json.dumps(row) + "\n" for row in rows)
            )
            for i, shard_rows in enumerate(shards_, 1):
                _write_fresh_text(
                    out_fd,
                    f"shard-{i:02d}.jsonl",
                    "".join(json.dumps(row) + "\n" for row in shard_rows),
                )
            _write_fresh_text(out_fd, "match-verdicts.jsonl", "")
        count = sum(len(row["pairs"]) for row in rows)
        print(
            f"matched audit worklist: {len(rows)} PRs, {count} pairs, "
            f"{len(shards_)} shards -> {out_dir}"
        )
        return 0

    if args.cmd == "validate-matched":
        out_dir = Path(args.out_dir)
        worklist = [
            json.loads(line)
            for line in (out_dir / "worklist.jsonl").read_text().splitlines()
            if line.strip()
        ]
        current_worklist = build_match_audit_worklist(
            Path(args.results), Path(args.sets), all_records=args.all_records
        )
        if worklist != current_worklist:
            print(
                "ERROR: persisted matched-audit worklist does not match current "
                "results and sets; regenerate it",
                file=sys.stderr,
            )
            return 1
        verdict_rows = []
        for path in args.verdicts:
            verdict_rows.extend(
                json.loads(line)
                for line in Path(path).read_text().splitlines()
                if line.strip()
            )
        errors = validate_match_audit(worklist, verdict_rows)
        if errors:
            for error in errors:
                print(f"ERROR: {error}", file=sys.stderr)
            return 1
        counts = Counter(row["verdict"] for row in verdict_rows)
        print(
            f"matched audit valid: {len(verdict_rows)} pairs "
            f"(same {counts['same']}, different {counts['different']}, "
            f"ambiguous {counts['ambiguous']})"
        )
        return 0

    out_dir = Path(args.out_dir)
    worklist = [
        json.loads(line)
        for line in (out_dir / "worklist.jsonl").read_text().splitlines()
        if line.strip()
    ]
    current_worklist = build_worklist(
        Path(args.results),
        Path(args.sets),
        Path(args.matched_audit_verdicts) if args.matched_audit_verdicts else None,
        all_records=args.all_records,
    )
    if worklist != current_worklist:
        print(
            "ERROR: persisted worklist does not match current scored results "
            "and sets; regenerate it before validating verdicts",
            file=sys.stderr,
        )
        return 1
    verdict_rows = []
    for p in args.verdicts:
        verdict_rows += [
            json.loads(line)
            for line in Path(p).read_text().splitlines()
            if line.strip()
        ]
    errors = validate(worklist, verdict_rows)
    if errors:
        for e in errors:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1
    c = Counter(v["verdict"] for v in verdict_rows)
    print(
        f"union valid: {len(verdict_rows)} verdicts "
        f"(tp {c['tp']}, hedge {c['hedge']}, noise {c['noise']}) "
        f"covers the worklist exactly"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
