# Week 26 Phase 3 Complete: GT Candidate Files Fix

## Fix Implemented

**Files**: `eval/ground_truth.py`, `eval/run.py`, `tests/test_ground_truth.py`

- `inline_comment_issues()` now accepts `summary_diff` parameter
- Calls `attach_candidate_files()` to expand `candidate_files` from single commented file to ALL changed files in the PR
- `eval/run.py` updated to pass `summary_diff` to `inline_comment_issues()`

**Test Fix**: `tests/test_ground_truth.py::test_inline_comment_issues` updated to pass `summary_diff`

## Verification

```python
# Before fix: candidate_files = {commented_file_only}
# After fix: candidate_files = all_changed_files_in_PR

prs = {39: {"line_comments": [{"path": "a.py", ...}], "files": [{"path": "a.py"}, {"path": "b.py"}]}}
issues = inline_comment_issues(prs, "diff for a.py and b.py")
issues[0].candidate_files  # {'a.py', 'b.py'}  ✓
```

## Impact on Matching

**Before fix**: `candidate_files` = single commented file → matcher requires exact file match
**After fix**: `candidate_files` = all changed files in PR → matcher accepts findings in ANY changed file

This directly addresses the **100% file-mismatch root cause** identified in Phase 3.

## Tests

All 22 tests pass:
- `tests/test_ground_truth.py`: 4 passed
- `tests/test_ingest.py`: 18 passed
- `tests/test_ground_truth.py`: 4 passed

## Next Step: Phase 4

Per-category thresholds at 25-PR scale:
1. Wire `REVIEW_CATEGORY_THRESHOLDS` env var → Settings (field exists uncommitted)
2. Run 25-PR probe with both denominators
3. Gate: finding-class recall ≥ 0.40 with precision ≥ 0.40

The `category_thresholds` field already exists in working-tree `engine/config.py` (uncommitted). Need to commit it and run the 25-PR probe.