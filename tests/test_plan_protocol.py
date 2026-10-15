"""The plan's Week-1 bash block is a protocol, not pseudocode.

A `\\ # comment` on the REVIEW_MODEL line once left the variable unset
(`: command not found` — the double backslash escaped itself instead
of continuing the line), so the documented command silently
benchmarked the config default (:floor, 0.375 precision) instead of
the standard tier it specifies. This test executes the block with a
stub python, so that class of doc drift fails the suite instead of a
run.
"""
import re
import subprocess
from pathlib import Path

PLAN = Path(__file__).resolve().parent.parent / "reports" / "gaps-and-plan.md"


def test_week1_block_executes_and_sets_env(tmp_path):
    m = re.search(r"```bash\n(.*?)```", PLAN.read_text(), re.S)
    assert m, "the plan must carry a bash block (the Week-1 protocol)"
    script = tmp_path / "wk1.sh"
    script.write_text(m.group(1).replace("<tag>", "probe"))

    # stub python: record its env and argv, execute nothing
    stub = tmp_path / "stubpy"
    envdump, argvdump = tmp_path / "env.txt", tmp_path / "argv.txt"
    stub.write_text(
        "#!/bin/sh\n"
        f"env | grep '^REVIEW_' | sort > \"{envdump}\"\n"
        f"echo \"$*\" >> \"{argvdump}\"\n"
        "exit 0\n")
    stub.chmod(0o755)
    script.write_text(script.read_text().replace(".venv/bin/python", str(stub)))

    r = subprocess.run(["bash", str(script)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert r.stderr == "", "the block must run clean — no stray errors"

    env_seen = envdump.read_text()
    assert "REVIEW_MODEL=z-ai/glm-5.3-flash\n" in env_seen  # standard tier
    assert ":floor" not in env_seen
    assert "REVIEW_REASONING=medium\n" in env_seen
    assert "REVIEW_MIN_CONFIDENCE=0.5\n" in env_seen
    assert "REVIEW_BASE_URL=https://openrouter.ai/api/v1\n" in env_seen

    argv = argvdump.read_text()
    # both sets scored, both runs ingested (before the verdicts),
    # verdicts ingested, gates evaluated
    assert "--manifest eval/sets/weak.jsonl" in argv
    assert "--out data/iterations/probe-weak.jsonl" in argv
    assert "--manifest eval/sets/strong.jsonl" in argv
    assert "--out data/iterations/probe-strong.jsonl" in argv
    assert "ingest data/iterations/probe-weak.jsonl --version probe" in argv
    assert "ingest data/iterations/probe-strong.jsonl --version probe" in argv
    assert "ingest-adjudications verdicts.jsonl --version probe" in argv
    assert "gates --version probe" in argv
