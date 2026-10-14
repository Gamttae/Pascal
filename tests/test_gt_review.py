"""TDD for eval.gt_review: review-comment ground truth parsing."""
from eval.gt_review import all_issues, line_comment_issues, review_body_issues

PR = {
    "number": 42,
    "files": [{"path": "src/a.py", "patch": "+x"}, {"path": "src/b.py", "patch": "+y"}],
    "line_comments": [
        {"path": "src/a.py", "line": 10,
         "body": "This drops the lock before the map read, so two goroutines "
                 "can see a torn view of the cache"},
        {"path": "src/b.py", "line": 20, "body": "Done"},
        {"path": "src/b.py", "line": 21, "body": "nit: rename this"},
    ],
    "reviews": [
        {"state": "CHANGES_REQUESTED",
         "body": "Please add a test for the empty-input path; the current "
                 "change will panic on nil"},
        {"state": "APPROVED",
         "body": "LGTM overall, this looks good to me, ship it whenever you "
                 "are ready"},
        {"state": "COMMENTED",
         "body": "<sub><sub>![P2 Badge](https://img/x)</sub></sub> Preserve "
                 "report archives from stream cleanup when the cleanup flag "
                 "is enabled"},
    ],
}


def test_line_comment_issues_keeps_substantive_only():
    issues = line_comment_issues(PR)
    assert len(issues) == 1
    assert issues[0].candidate_files == {"src/a.py"}
    assert "lock" in issues[0].description


def test_review_body_issues_filters_approvals_and_badges():
    issues = review_body_issues(PR)
    assert len(issues) == 2  # CHANGES_REQUESTED + badge-stripped COMMENTED; LGTM dropped
    assert all(i.candidate_files == {"src/a.py", "src/b.py"} for i in issues)
    assert "empty-input" in issues[0].description
    assert not issues[1].description.startswith("<sub>")


def test_review_body_issues_keeps_approval_prefixed_findings():
    """A body that opens with an approval-ish word but carries a real
    finding is ground truth — dropping it understated the human-comment
    denominator (the audit found 24 such bodies, 15 substantive)."""
    pr = {"number": 7, "files": [{"path": "src/a.py", "patch": "+x"}],
          "reviews": [
              {"state": "COMMENTED",
               "body": "Nice catch overall, but this breaks the retry path on "
                       "Windows because the socket is closed before the flush"},
              {"state": "APPROVED",
               "body": "Thanks!"},
              {"state": "COMMENTED",
               "body": "Nice"},
          ]}
    issues = review_body_issues(pr)
    assert len(issues) == 1
    assert "retry path" in issues[0].description


def test_all_issues():
    assert len(all_issues(PR)) == 3
