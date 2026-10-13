"""TDD for engine.prompt: structure, truncation, version stamping."""
from engine.prompt import MAX_TOTAL_LINES, PROMPT_VERSION, build_messages


def test_messages_shape():
    msgs = build_messages("Add feature", "because reasons",
                          [{"path": "a.py", "patch": "+x = 1"}])
    assert [m["role"] for m in msgs] == ["system", "user"]
    assert "precision, not silence" in msgs[0]["content"]
    assert "json" in msgs[0]["content"].lower()
    user = msgs[1]["content"]
    assert "# PR: Add feature" in user
    assert "because reasons" in user
    assert "### a.py" in user
    assert "+x = 1" in user


def test_empty_patch_and_body_handled():
    msgs = build_messages("t", "", [{"path": "a.py", "patch": ""},
                                    {"path": "b.py", "patch": "+y"}])
    user = msgs[1]["content"]
    assert "### a.py" not in user
    assert "### b.py" in user


def test_long_patch_truncated():
    patch = "\n".join(f"+line {i}" for i in range(900))
    msgs = build_messages("t", "b", [{"path": "big.py", "patch": patch}])
    user = msgs[1]["content"]
    assert "truncated 500 more lines" in user
    assert PROMPT_VERSION == "v4"


def test_total_size_capped_proportionally():
    """Many large patches: every file keeps a share, total stays bounded."""
    files = [{"path": f"f{i}.py", "patch": "\n".join(f"+x {j}" for j in range(500))}
             for i in range(20)]
    msgs = build_messages("t", "b", files)
    user = msgs[1]["content"]
    # every file still reviewed
    for i in range(20):
        assert f"### f{i}.py" in user
    # total diff lines bounded (20 files x proportional share of 4000)
    diff_lines = sum(1 for line in user.splitlines()
                     if line.startswith(("+", "-")) and not line.startswith(("+++", "---")))
    assert diff_lines <= MAX_TOTAL_LINES + 20 * 2  # slack for per-file floor
    # and proportional: no single file keeps its full 500 lines
    assert "truncated" in user
