"""The plan's Week-1 bash block is a protocol, not pseudocode.

Two failure modes are guarded here, both found by review after the
block had "passed" a weaker test:

- A `\\ # comment` on the REVIEW_MODEL line once left the variable
  unset (`: command not found` — the double backslash escaped itself
  instead of continuing the line), so the documented command silently
  benchmarked the config default (:floor, 0.375 precision) instead of
  the standard tier it specifies.
- The block once instructed two `eval.store ingest` commands under one
  `--version` tag. `ingest` is delete-then-insert per version, so the
  second ingest wiped the first set's rows: the gates saw
  `weak: 0 posted` and the verdicts ingest died on phantom references.

The test therefore executes the block end to end against a real temp
DB: only the benchmark invocation (the LLM/network part) is stubbed,
with a results fabricator; `ingest`, the referential check, and
`gates` all run for real. A stub that merely records argv structurally
cannot catch store-level ordering bugs.
"""
import json
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PLAN = REPO / ".hermes" / "plans" / "gaps-and-plan.md"

STUB = '''#!/usr/bin/env python3
"""Stand-in for the review engine: fabricate results-shaped records
from the manifest, delegate everything else to the real interpreter."""
import json, os, sys
from pathlib import Path

VENV_PY = "@@VENV_PY@@"
argv = sys.argv[1:]
if "-m" not in argv:
    sys.exit(f"stub: unexpected invocation {argv!r}")
mod = argv[argv.index("-m") + 1]

def opt(name):
    return argv[argv.index(name) + 1] if name in argv else None

if mod == "eval.benchmark":
    manifest, out = opt("--manifest"), opt("--out")
    recs = []
    for line in Path(manifest).read_text().splitlines():
        if not line.strip():
            continue
        e = json.loads(line)
        recs.append({
            "repo": e["repo"], "number": e["number"], "status": "ok",
            "title": "stub", "model": "stub", "min_confidence": 0.5,
            "reasoning": "medium",
            "engine_comments": [
                {"path": "a.py", "line": i + 1, "severity": "major",
                 "category": "correctness", "title": f"c{i}",
                 "body": "b", "confidence": 0.8} for i in range(10)],
            "matched": [{"comment": {"title": f"c{i}"}, "issue_id": f"g{i}"}
                        for i in range(9)],
            "gt_issues": [
                {"id": f"g{i}", "kind": "line", "severity": "inline",
                 "title": "h", "description": "d", "files": ["a.py"],
                 "matched": i < 9} for i in range(10)],
            "metrics": {"engine_comments": 10, "matched": 9, "nits": 0,
                        "gt_issues": 10, "matched_gt": 9,
                        "precision": 0.9, "recall": 0.9}})
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text("".join(json.dumps(r) + "\\n" for r in recs))
    env = {k: v for k, v in os.environ.items() if k.startswith("REVIEW_")}
    Path("stub-env.json").write_text(json.dumps(env, sort_keys=True))
    print(f"stub benchmark: {len(recs)} records -> {out}")
    sys.exit(0)

if mod.startswith("eval.store"):
    os.execv(VENV_PY, [VENV_PY, *argv])

sys.exit(f"stub: unexpected module {mod!r}")
'''


def test_week1_block_executes_end_to_end(tmp_path):
    m = re.search(r"```bash\n(.*?)```", PLAN.read_text(), re.S)
    assert m, "the plan must carry a bash block (the Week-1 protocol)"

    # Isolated cwd: `eval` is symlinked so `-m eval.store` and
    # `--sets eval/sets` resolve against the real sets, while every
    # file the run writes (data/, verdicts.jsonl) lands in tmp_path.
    (tmp_path / "eval").symlink_to(REPO / "eval")
    (tmp_path / "data").mkdir()
    stub = tmp_path / "stubpy"
    stub.write_text(STUB.replace("@@VENV_PY@@",
                                 str(REPO / ".venv" / "bin" / "python")))
    stub.chmod(0o755)

    # The human step the block cannot do: exhaustive verdicts for the
    # weak set's unmatched comments (the stub's c9 is the one
    # unmatched title per PR — c0..c8 are matched).
    weak = [json.loads(line) for line in
            (REPO / "eval" / "sets" / "weak.jsonl").read_text().splitlines()
            if line.strip()]
    (tmp_path / "verdicts.jsonl").write_text("".join(json.dumps(
        {"repo": e["repo"], "number": e["number"], "title": "c9",
         "verdict": "tp", "evidence": "stub"}) + "\n" for e in weak))

    script = tmp_path / "wk1.sh"
    script.write_text(m.group(1).replace("<tag>", "probe")
                      .replace(".venv/bin/python", str(stub)))
    r = subprocess.run(["bash", str(script)], capture_output=True,
                       text=True, cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    assert r.stderr == "", "the block must run clean — no stray errors"

    env_seen = json.loads((tmp_path / "stub-env.json").read_text())
    assert env_seen["REVIEW_MODEL"] == "z-ai/glm-5.3-flash"  # standard tier
    assert ":floor" not in env_seen["REVIEW_MODEL"]
    assert env_seen["REVIEW_REASONING"] == "medium"
    assert env_seen["REVIEW_MIN_CONFIDENCE"] == "0.5"
    assert env_seen["REVIEW_BASE_URL"] == "https://openrouter.ai/api/v1"

    # Both sets scored AND still present after the whole sequence —
    # a second ingest under one version tag wipes the first set.
    assert "weak: 1000 posted / 900 matched / 100 unmatched" in r.stdout
    assert "strong: 1000 posted" in r.stdout
    # The gates command is the script's last command, so rc 0 means
    # all five gates passed on the fabricated run.
    assert "[PASS] noise <= live bar" in r.stdout
    assert "[PASS] true precision >= 0.85" in r.stdout
    assert "[PASS] strong-set precision >= 0.809" in r.stdout
