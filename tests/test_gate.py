"""TDD for engine.gate: the precision rules."""
from engine.gate import apply_gate, passes_gate
from engine.schema import Comment


def _c(**kw):
    base = dict(path="a.py", line=10, severity="minor", category="correctness",
                title="t", body="b", confidence=0.8)
    base.update(kw)
    return Comment(**base)


def test_confidence_floor_drops_unsure_findings():
    unsure = _c(confidence=0.65)
    assert passes_gate(unsure, min_confidence=0.7, allow_nits=False) is False
    assert passes_gate(unsure, min_confidence=0.6, allow_nits=False) is True


def test_nits_dropped_unless_allowed_and_confident():
    nit = _c(severity="nit", confidence=0.95)
    assert passes_gate(nit, min_confidence=0.7, allow_nits=False) is False
    assert passes_gate(nit, min_confidence=0.7, allow_nits=True) is True
    unsure_nit = _c(severity="nit", confidence=0.75)
    assert passes_gate(unsure_nit, min_confidence=0.7, allow_nits=True) is False


def test_style_category_needs_high_confidence_even_when_not_nit():
    style = _c(category="style", confidence=0.8)
    assert passes_gate(style, min_confidence=0.7, allow_nits=False) is False
    style_hi = _c(category="style", confidence=0.95)
    assert passes_gate(style_hi, min_confidence=0.7, allow_nits=False) is True


def test_dedupe_keeps_most_confident_on_same_line():
    a = _c(line=100, confidence=0.9, title="first")
    b = _c(line=102, confidence=0.8, title="second")   # within ±3
    c = _c(line=100, confidence=0.7, title="first")    # same title
    out = apply_gate([a, b, c], min_confidence=0.7, allow_nits=False)
    assert out == [a]


def test_apply_gate_filters_then_dedupes():
    keep = _c(severity="blocker", confidence=0.95, line=1, title="real bug")
    drop = _c(confidence=0.5, line=2, title="noise")
    out = apply_gate([keep, drop], min_confidence=0.7, allow_nits=False)
    assert out == [keep]
