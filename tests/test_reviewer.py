"""TDD for engine.reviewer: parse robustness, clamping, gate integration."""
from engine import reviewer
from engine.config import Settings


def _settings(**kw):
    base = dict(base_url="u", api_key="k", model="m", min_confidence=0.7, allow_nits=False)
    base.update(kw)
    return Settings(**base)


def _pr():
    return {"number": 39, "title": "t", "body": "",
            "files": [{"path": "a.py", "patch": "+x"}]}


def test_parse_findings_handles_prose_and_bad_json():
    assert reviewer.parse_findings("no json here") == []
    assert reviewer.parse_findings('```json\n[{"path": "a.py", "line": 1, "confidence": 0.9}]\n```') == [
        {"path": "a.py", "line": 1, "confidence": 0.9}
    ]


def test_to_comment_clamps_and_defaults():
    c = reviewer.to_comment({"path": "a.py", "line": "-5", "confidence": "9",
                             "severity": "CRITICAL", "title": " T ", "body": " b "})
    assert c is not None
    assert (c.line, c.confidence, c.severity, c.title, c.body) == (0, 1.0, "minor", "T", "b")
    assert reviewer.to_comment({"line": 3, "confidence": 0.9}) is None  # no path


def test_review_pr_applies_gate_and_sorts(monkeypatch):
    payload = ('[{"path": "a.py", "line": 10, "severity": "blocker",'
               ' "category": "data-loss", "title": "real", "body": "b", "confidence": 0.95},'
               ' {"path": "a.py", "line": 11, "severity": "nit", "title": "noise",'
               ' "body": "b", "confidence": 0.99}]')
    monkeypatch.setattr(reviewer, "chat", lambda *a, **k: payload)
    out = reviewer.review_pr(_pr(), _settings())
    assert len(out) == 1
    assert out[0].title == "real"
