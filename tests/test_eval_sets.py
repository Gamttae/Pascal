"""TDD for eval.eval_sets: fixed iteration-set selection."""
import json
from collections import Counter

from eval import eval_sets


def _ok(repo, number, comments, matched, gt, model=eval_sets.STANDARD_MODEL):
    return {"repo": repo, "number": number, "status": "ok", "model": model,
            "engine_comments": [{"title": f"c{i}"} for i in range(comments)],
            "matched": [{"comment": {"title": f"c{i}"}, "issue_id": f"g{i}"}
                        for i in range(matched)],
            "metrics": {"engine_comments": comments, "matched": matched,
                        "gt_issues": gt,
                        "precision": (matched / comments) if comments else None}}


def _nogt(repo, number, model=eval_sets.STANDARD_MODEL):
    return {"repo": repo, "number": number, "status": "no-ground-truth",
            "model": model, "engine_comments": [], "metrics": {}}


def _write(tmp_path, recs):
    p = tmp_path / "results.jsonl"
    p.write_text("".join(json.dumps(r) + "\n" for r in recs))
    return p


def test_criteria_hold_for_every_member(tmp_path):
    """Every weak-A member is confident-wrong; every weak-B member is
    silent-with-rich-gt; every strong member clears the bar."""
    recs = []
    # enough weak-A candidates across repos to fill 60
    for i in range(70):
        recs.append(_ok(f"r{i % 7}/lib", 100 + i, comments=3, matched=0, gt=5))
    # weak-B candidates
    for i in range(60):
        recs.append(_ok(f"s{i % 6}/lib", 200 + i, comments=0, matched=0, gt=8))
    # strong candidates
    for i in range(120):
        recs.append(_ok(f"t{i % 12}/lib", 300 + i, comments=2, matched=2, gt=6))
    # decoys that must never be selected
    recs.append(_ok("x/lib", 1, comments=5, matched=2, gt=5))   # middling band (0.4)
    recs.append(_ok("x/lib", 2, comments=2, matched=0, gt=1))   # weak-A but gt too low
    recs.append(_ok("x/lib", 3, comments=0, matched=0, gt=3))   # weak-B but gt too low
    recs.append(_ok("x/lib", 4, comments=2, matched=2, gt=1))   # strong but gt too low
    recs.append(_ok("x/lib", 5, comments=1, matched=1, gt=9))   # strong but too few comments
    recs.append(_nogt("x/lib", 7))                              # no ground truth
    recs.append(_ok("x/lib", 8, comments=3, matched=0, gt=5,
                    model="z-ai/glm-5.3-flash:floor"))          # wrong tier

    sets = eval_sets.select(_write(tmp_path, recs))
    weak, strong = sets["weak"], sets["strong"]

    assert len(weak) == 100 and len(strong) == 100
    strata = [e["stratum"] for e in weak]
    assert strata.count("A-confident-wrong") == 60
    assert strata.count("B-silent-where-humans-rich") == 40
    selected = {(e["repo"], e["number"]) for e in weak} | {(e["repo"], e["number"]) for e in strong}
    assert not any(k[0] == "x/lib" for k in selected)


def test_deterministic_same_seed(tmp_path):
    recs = [_ok(f"r{i}/lib", i, comments=3, matched=0, gt=5) for i in range(70)]
    recs += [_ok(f"s{i}/lib", i, comments=0, matched=0, gt=8) for i in range(60)]
    recs += [_ok(f"t{i}/lib", i, comments=2, matched=2, gt=6) for i in range(120)]
    p = _write(tmp_path, recs)
    assert eval_sets.select(p) == eval_sets.select(p)


def test_repo_caps_enforced(tmp_path):
    recs = [_ok("one/lib", i, comments=3, matched=0, gt=5) for i in range(200)]
    recs += [_ok("two/lib", i, comments=0, matched=0, gt=8) for i in range(200)]
    recs += [_ok("three/lib", i, comments=2, matched=2, gt=6) for i in range(200)]
    sets = eval_sets.select(_write(tmp_path, recs))
    weakA = Counter(e["repo"] for e in sets["weak"]
                    if e["stratum"].startswith("A"))
    weakB = Counter(e["repo"] for e in sets["weak"]
                    if e["stratum"].startswith("B"))
    strong = Counter(e["repo"] for e in sets["strong"])
    assert all(n <= eval_sets.WEAK_A_REPO_CAP for n in weakA.values())
    assert all(n <= eval_sets.WEAK_B_REPO_CAP for n in weakB.values())
    assert all(n <= eval_sets.STRONG_REPO_CAP for n in strong.values())


def test_main_writes_files(tmp_path):
    recs = [_ok(f"r{i % 7}/lib", 100 + i, comments=3, matched=0, gt=5) for i in range(70)]
    recs += [_ok(f"s{i % 6}/lib", 200 + i, comments=0, matched=0, gt=8) for i in range(60)]
    recs += [_ok(f"t{i % 12}/lib", 300 + i, comments=2, matched=2, gt=6) for i in range(120)]
    p = _write(tmp_path, recs)
    out = tmp_path / "sets"
    assert eval_sets.main([str(p), "--out", str(out)]) == 0
    assert len((out / "weak.jsonl").read_text().splitlines()) == 100
    assert len((out / "strong.jsonl").read_text().splitlines()) == 100
    readme = (out / "README.md").read_text()
    assert "regression guard" in readme and "confident-wrong" in readme
