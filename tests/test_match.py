"""TDD for eval.match: token overlap and the file+signal match rule."""
from engine.schema import Comment
from eval.ground_truth import GroundTruthIssue
from eval.match import comment_matches_issue, match_all, shared_tokens


def _c(path="web/routes/streaming_service.py", line=310, title="", body="", conf=0.9):
    return Comment(path=path, line=line, severity="major", category="correctness",
                   title=title, body=body, confidence=conf)


def _issue(line: int | None = 310):
    return GroundTruthIssue(pr=40, id="D1",
                            title="non-streaming fallback report discarded after a stalled stream",
                            description="_stream_hollow declared any run with events "
                                        "non-empty hollow then finalized with only "
                                        "the streamed aggregate",
                            severity="critical",
                            candidate_files={"web/routes/streaming_service.py"},
                            line=line)


def test_shared_tokens_semantic_pair():
    a = "discard fallback report when the stream stalls"
    b = "non-streaming fallback report discarded after a stalled stream"
    assert len(shared_tokens(a, b)) >= 3


def test_shared_tokens_unrelated_pair():
    a = "consider renaming this variable"
    b = "migration could overwrite live artifacts"
    assert len(shared_tokens(a, b)) < 3


def test_match_by_token_overlap():
    c = _c(line=999, title="discard fallback report when the stream stalls",
           body="the hollow check drops run_one fallback report")
    assert comment_matches_issue(c, _issue()) is True


def test_match_by_line_proximity():
    """Proximity means the engine comment sits at the same code region as
    THAT issue's anchor line — not near any human comment or any changed
    code anywhere in the file."""
    c = _c(line=340, title="unrelated wording", body="zzz")
    assert comment_matches_issue(c, _issue()) is True
    c_far = _c(line=500, title="unrelated wording", body="zzz")
    assert comment_matches_issue(c_far, _issue()) is False


def test_match_requires_candidate_file():
    c = _c(path="config.py", line=310, title="discard fallback report when the stream stalls",
           body="b")
    assert comment_matches_issue(c, _issue()) is False


def test_body_issue_without_anchor_matches_on_tokens_only():
    """A whole-PR body issue has no anchor line; proximity must not fire."""
    issue = _issue(line=None)
    c = _c(line=311, title="unrelated wording", body="zzz")
    assert comment_matches_issue(c, issue) is False
    c2 = _c(line=311, title="discard fallback report when the stream stalls",
            body="the hollow check drops run_one fallback report")
    assert comment_matches_issue(c2, issue) is True


def test_proximity_does_not_match_other_issues_anchors():
    """The engine comment is near a DIFFERENT issue's anchor but far from
    this one's — no match on proximity (the old file-wide rule fired
    here)."""
    issue = _issue(line=310)
    c = _c(line=420, title="unrelated wording", body="zzz")
    other = _issue(line=420)
    assert comment_matches_issue(c, issue) is False
    assert comment_matches_issue(c, other) is True


def test_match_all_is_one_to_one():
    c1 = _c(title="discard fallback report when the stream stalls", conf=0.9)
    c2 = _c(title="stalled stream discards the fallback report", conf=0.8)
    pairs = match_all([c1, c2], [_issue()])
    assert len(pairs) == 1 and pairs[0][0] is c1
