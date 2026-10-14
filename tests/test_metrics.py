"""TDD for eval.metrics: pure arithmetic on synthetic data."""
from engine.schema import Comment
from eval.ground_truth import GroundTruthIssue
from eval.metrics import bar_report, evaluate


def _c(sev="major", conf=0.9):
    return Comment(path="a.py", line=1, severity=sev, category="correctness",
                   title="t", body="b", confidence=conf)


def _issue(pr=39, sev="medium", iid="D1", line=1):
    return GroundTruthIssue(pr=pr, id=iid, title="t", description="d",
                            severity=sev, candidate_files={"a.py"},
                            line=line)


def test_per_pr_precision_and_recall():
    issues = [_issue(sev="critical"), _issue(iid="D2")]
    comments = {39: [_c()]}
    per_pr, agg = evaluate(comments, issues, [39])
    m = per_pr[0]
    assert m.engine_comments == 1 and m.matched == 1
    assert m.precision == 1.0
    assert m.recall == 0.5          # 1 of 2 issues matched
    assert m.matched_critical == 1 and m.gt_critical == 1
    assert agg.recall == 0.5 and agg.precision == 1.0


def test_zero_comments_zero_division_guards():
    per_pr, agg = evaluate({}, [_issue()], [39])
    assert per_pr[0].precision is None
    assert agg.precision == 0.0 and agg.recall == 0.0 and agg.nit_rate == 0.0


def test_nit_rate_counts_nits():
    comments = {39: [_c(sev="nit"), _c(sev="major")]}
    per_pr, agg = evaluate(comments, [], [39])
    assert agg.nits == 1 and agg.nit_rate == 0.5


def test_median_and_bar():
    comments = {39: [_c()], 40: [_c(), _c(), _c(), _c(), _c()]}
    per_pr, agg = evaluate(comments, [], [39, 40])
    assert agg.median_comments_per_pr == 3.0
    rows = dict((r[0], r) for r in bar_report(agg))
    assert rows["median comments/PR"][3] is True    # 3.0 <= 4.0
    assert rows["critical recall"][3] is False      # 0/0 issues -> 0.0 < 1.0
