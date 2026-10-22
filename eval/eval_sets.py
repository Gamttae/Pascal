"""Fixed iteration sets: 100 weak PRs + 100 strong PRs for before/after comparison.

Engine iterations must be measured against a *fixed* PR set, not the
growing corpus, or the numbers are not comparable. This module builds
two disjoint sets from a scored results file:

- **weak** — PRs where the engine underperforms, split into the two
  failure modes the blind audit found dominant:
  - stratum A "confident-wrong" (target 60): the engine posted ≥ 2
    comments but ≤ 1/3 matched a human — the noise failure mode (36%
    of unmatched comments adjudicated noise in the fresh blind audit).
    The pool caps out near 42: the confident-wrong signature is rare on
    well-reviewed PRs, so the remainder of the weak set comes from
    stratum B — a constraint worth stating, not hiding.
  - stratum B "silent-where-humans-rich" (fills the remainder): the
    engine posted nothing while humans left ≥ 6 comments — the
    yield/recall failure mode (53% of PRs get zero comments; on those,
    humans left a median of 4)
- **strong** (100): ≥ 50% of the engine's comments matched a human,
  with ≥ 2 comments posted and ≥ 4 human comments — the regression
  guard: iteration must not degrade these.

Selection rules (all deterministic, seed-pinned):
- pool = scored records (status ok) on the standard model tier only —
  the `:floor` segment is excluded so tier quality drift cannot
  confound an iteration comparison
- "substantial content / real-world review": ≥ 4 human comments
  (strong, weak-A) or ≥ 6 (weak-B); every PR is a merged PR with real
  review activity by dataset construction
- per-repo caps force diversity (15 strong, 12 weak-A, 10 weak-B) so a
  set cannot be 30% one repo
- seeded shuffle, then quota fill; output sorted by (repo, number)

    unset PYTHONPATH && .venv/bin/python -m eval.eval_sets \
        data/results-rescored.jsonl --out eval/sets
"""
from __future__ import annotations

import argparse
import json
import random
from collections import Counter
from pathlib import Path

SEED = 20261014
STANDARD_MODEL = "z-ai/glm-5.3-flash"  # :floor segment excluded (tier drift)

STRONG_N = 100
STRONG_MIN_PRECISION = 0.5
STRONG_MIN_COMMENTS = 2
STRONG_MIN_GT = 4
STRONG_REPO_CAP = 15        # pool is repo-concentrated; 15% from one repo
# still spans 16 repos

WEAK_A_TARGET = 60         # confident-wrong; the pool caps out near 42
WEAK_A_MAX_PRECISION = 0.34
WEAK_A_MIN_COMMENTS = 2
WEAK_A_MIN_GT = 2
WEAK_A_REPO_CAP = 12

WEAK_B_MIN_GT = 6          # silent-where-humans-rich; fills the remainder
WEAK_B_REPO_CAP = 10
WEAK_N = 100


def _load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _precision(r: dict) -> float:
    return r["metrics"].get("precision") or 0.0


def select(results_path: str | Path) -> dict[str, list[dict]]:
    """Return {'weak': [...], 'strong': [...]} — deterministic for a file."""
    recs = _load(Path(results_path))
    ok = [r for r in recs if r.get("status") == "ok"
          and r.get("model") == STANDARD_MODEL]
    rng = random.Random(SEED)

    def quota(pool: list[dict], n: int, cap: int, why) -> list[dict]:
        rng.shuffle(pool)
        counts: Counter[str] = Counter()
        out = []
        for r in pool:
            if len(out) >= n:
                break
            if counts[r["repo"]] >= cap:
                continue
            counts[r["repo"]] += 1
            out.append({
                "repo": r["repo"], "number": r["number"],
                "reason": why(r),
            })
        return sorted(out, key=lambda e: (e["repo"], e["number"]))

    def why_a(r: dict) -> str:
        m = r["metrics"]
        return (f"confident-wrong: {m['engine_comments']} comments, "
                f"{m['matched']} matched (precision {_precision(r):.2f}), "
                f"{m['gt_issues']} human comments")

    def why_b(r: dict) -> str:
        m = r["metrics"]
        return f"silent-where-humans-rich: 0 comments, {m['gt_issues']} human comments"

    def why_strong(r: dict) -> str:
        m = r["metrics"]
        return (f"strong: {m['engine_comments']} comments, "
                f"{m['matched']} matched (precision {_precision(r):.2f}), "
                f"{m['gt_issues']} human comments")

    weak_a = quota(
        [r for r in ok if r["metrics"]["engine_comments"] >= WEAK_A_MIN_COMMENTS
         and _precision(r) <= WEAK_A_MAX_PRECISION
         and r["metrics"]["gt_issues"] >= WEAK_A_MIN_GT],
        WEAK_A_TARGET, WEAK_A_REPO_CAP, why_a)
    weak_b = quota(
        [r for r in ok if r["metrics"]["engine_comments"] == 0
         and r["metrics"]["gt_issues"] >= WEAK_B_MIN_GT],
        WEAK_N - len(weak_a), WEAK_B_REPO_CAP, why_b)
    strong = quota(
        [r for r in ok if r["metrics"]["engine_comments"] >= STRONG_MIN_COMMENTS
         and _precision(r) >= STRONG_MIN_PRECISION
         and r["metrics"]["gt_issues"] >= STRONG_MIN_GT],
        STRONG_N, STRONG_REPO_CAP, why_strong)

    weak = ([dict(e, stratum="A-confident-wrong") for e in weak_a]
            + [dict(e, stratum="B-silent-where-humans-rich") for e in weak_b])
    return {"weak": weak, "strong": strong}


def render_readme(sets: dict[str, list[dict]], results_name: str) -> str:
    weak, strong = sets["weak"], sets["strong"]
    n_a = sum(1 for e in weak if e["stratum"].startswith("A"))
    n_b = len(weak) - n_a
    lines = [
        "# Fixed iteration sets",
        "",
        f"Generated by `eval/eval_sets.py` (seed {SEED}) from "
        f"`{results_name}` — deterministic: re-running reproduces these files.",
        "",
        "Engine iterations are measured against these fixed sets, not the",
        "growing corpus, so before/after numbers are comparable. Every PR is",
        "a merged PR with real review activity; both sets require rich human",
        "review (≥ 2 comments for the confident-wrong stratum, ≥ 6 for the",
        "silent stratum, ≥ 4 for strong) so precision and recall have signal.",
        "The `:floor` model tier is excluded so tier quality drift cannot",
        "confound a comparison.",
        "",
        "| set | stratum | n | what it targets |",
        "|---|---|---|---|",
        f"| weak | A-confident-wrong | {n_a} "
        "| the noise failure mode — engine posted ≥ 2, ≤ 1/3 matched |",
        f"| weak | B-silent-where-humans-rich | {n_b} "
        "| the yield/recall failure mode — engine silent, humans rich |",
        f"| strong | — | {len(strong)} "
        "| the regression guard — ≥ 50% of comments matched |",
        "",
        f"**Stratum A is pool-limited ({n_a} of {WEAK_A_TARGET} targeted):** the",
        "confident-wrong signature (posted multiple comments, most unmatched)",
        "is rare on well-reviewed PRs — the engine usually posts nothing",
        "rather than posting wrong. A *hypothesis* worth testing on the full",
        "corpus (noise rate vs human-comment density), not an established",
        "finding: the strata were selected under asymmetric thresholds",
        "(gt ≥ 2 for A, ≥ 6 for B), so the apparent concentration is partly",
        "circular by construction — the selected A PRs' gt actually ranges",
        "2–28 (median 5), overlapping B's range.",
        "",
        "## How to use",
        "",
        "1. Run the engine on every PR in `weak.jsonl` and `strong.jsonl`",
        "   in **one** run over a combined manifest",
        "   (`cat eval/sets/weak.jsonl eval/sets/strong.jsonl`) with the",
        "   candidate configuration.",
        "2. Score with `eval.benchmark` semantics, then **ingest once**:",
        "   `python -m eval.store ingest <run>.jsonl --version <tag>` —",
        "   `ingest` replaces all rows for a version (delete-then-insert,",
        "   for idempotent re-ingest), so a second ingest under the same",
        "   tag would wipe the first set; never split the run across",
        "   ingests. Adjudication verdicts are validated against the",
        "   run's engine comments, so the run must be in the store before",
        "   the verdicts, and the verdict `--version` must equal the",
        "   run's tag.",
        "3. Generate an exhaustive worklist from the exact results file and",
        "   fixed sets with `.venv/bin/python scripts/adjudicate_worklist.py worklist`.",
        "   adjudicate the *unmatched* comments mechanically against each PR's code",
        "   (baseline: 95 comments — exhaustive, not sampled). Each verdict",
        "   row includes `record_fingerprint` and `comment_index`.",
        "4. Validate the shard union against the current results and sets with",
        "   `.venv/bin/python scripts/adjudicate_worklist.py validate --out-dir <adj-dir>",
        "   --results <run>.jsonl --sets eval/sets --verdicts <shard union>`.",
        "   The store independently checks each identity against the ingested",
        "   version. Then ingest the validated union with",
        "   `python -m eval.store ingest-adjudications verdicts.jsonl",
        "   --version <tag>` and read it with",
        "   `python -m eval.store adjudications --version <tag>`.",
        "   The gates read only these verdicts (a stray verdict on a",
        "   matched or strong-set comment cannot move them) and report",
        "   n/a until every unmatched weak comment has one.",
        "5. Evaluate all Week-1 gates in one command — no hand arithmetic:",
        "   `python -m eval.store gates --version <tag>` (exit 0 = all pass).",
        "",
        "Acceptance bar for an iteration: weak-set blind-adjudicated noise",
        "rate down, true precision up, weak-set posted volume held (the",
        "anti-silence floor), and strong-set human-matched precision not",
        "regressed below its frozen baseline of 0.809 (182/225).",
        "",
    ]
    for name, entries in (("weak", weak), ("strong", strong)):
        repos = Counter(e["repo"] for e in entries)
        lines += [f"## {name}.jsonl — {len(entries)} PRs", ""]
        lines += [f"- repos: {len(repos)} (cap enforced for diversity)", ""]
        lines += ["| repo | n |", "|---|---|"]
        for repo, n in repos.most_common():
            lines.append(f"| {repo} | {n} |")
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("results", help="scored results JSONL")
    ap.add_argument("--out", default="eval/sets", help="output directory")
    args = ap.parse_args(argv)

    sets = select(args.results)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, entries in sets.items():
        (out / f"{name}.jsonl").write_text(
            "".join(json.dumps(e) + "\n" for e in entries))
    (out / "README.md").write_text(
        render_readme(sets, Path(args.results).name))

    weak_keys = {(e["repo"], e["number"]) for e in sets["weak"]}
    strong_keys = {(e["repo"], e["number"]) for e in sets["strong"]}
    assert not (weak_keys & strong_keys), "weak and strong sets must be disjoint"
    assert len(weak_keys) == 100, f"weak set is {len(weak_keys)}, expected 100"
    assert len(strong_keys) == 100, f"strong set is {len(strong_keys)}, expected 100"
    print(f"wrote {out}/weak.jsonl ({len(weak_keys)}), {out}/strong.jsonl "
          f"({len(strong_keys)}), README.md — disjoint, seed {SEED}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
