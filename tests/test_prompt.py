"""TDD for engine.prompt: structure, truncation, version stamping."""
from engine.prompt import PROMPT_VERSION, build_messages


def test_messages_shape():
    msgs = build_messages("Add feature", "because reasons",
                          [{"path": "a.py", "patch": "+x = 1"}])
    assert [m["role"] for m in msgs] == ["system", "user"]
    assert "precision-first" in msgs[0]["content"]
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
    assert PROMPT_VERSION == "v1"
