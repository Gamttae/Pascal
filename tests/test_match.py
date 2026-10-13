"""TDD for eval.match: token overlap and the file+signal match rule."""
from engine.schema import Comment
from eval.ground_truth import GroundTruthIssue
from eval.match import comment_matches_issue, match_all, shared_tokens


def _c(path="web/routes/streaming_service.py", line=310, title="", body="", conf=0.9):
    return Comment(path=path, line=line, severity="major", category="correctness",
                   title=title, body=body, confidence=conf)


def _issue():
    return GroundTruthIssue(pr=40, id="D1",
                            title="non-streaming fallback report discarded after a stalled stream",
                            description="_stream_hollow declared any run with events "
                                        "non-empty hollow then finalized with only "
                                        "the streamed aggregate",
                            severity="critical",
                            candidate_files={"web/routes/streaming_service.py"})


def test_shared_tokens_semantic_pair():
    a = "discard fallback report when the stream stalls"
    b = "non-streaming fallback report discarded after a stalled stream"
    assert len(shared_tokens(a, b)) >= 3


def test_shared_tokens_unrelated_pair():
    a = "consider renaming this variable"
    b = "migration could overwrite live artifacts"
    assert len(shared_tokens(a, b)) < 3


def test_match_by_token_overlap():
    hunk = {"web/routes/streaming_service.py": {310, 311}}
    c = _c(line=999, title="discard fallback report when the stream stalls",
           body="the hollow check drops run_one fallback report")
    assert comment_matches_issue(c, _issue(), hunk) is True


def test_match_by_line_proximity():
    hunk = {"web/routes/streaming_service.py": {310, 311}}
    c = _c(line=340, title="unrelated wording", body="zzz")
    assert comment_matches_issue(c, _issue(), hunk) is True
    c_far = _c(line=500, title="unrelated wording", body="zzz")
    assert comment_matches_issue(c_far, _issue(), hunk) is False


def test_match_requires_candidate_file():
    hunk = {"web/routes/streaming_service.py": {310}}
    c = _c(path="config.py", line=310, title="discard fallback report when the stream stalls",
           body="b")
    assert comment_matches_issue(c, _issue(), hunk) is False


def test_match_all_is_one_to_one():
    hunk = {"web/routes/streaming_service.py": {310}}
    c1 = _c(title="discard fallback report when the stream stalls", conf=0.9)
    c2 = _c(title="stalled stream discards the fallback report", conf=0.8)
    pairs = match_all([c1, c2], [_issue()], hunk)
    assert len(pairs) == 1 and pairs[0][0] is c1
