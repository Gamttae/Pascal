# Task: Blind matched-pair audit for Review-Agent

You are auditing matcher-positive pairs: for each pair, an automated token matcher
claimed a REVIEW-AGENT engine comment corresponds to a specific HUMAN ground-truth
review comment (identified by `issue_id`). Your job is to judge, against the ACTUAL
PR source at the pinned head SHA, whether the two comments describe the SAME
underlying issue.

## Inputs
- A shard JSONL file (path given in the task). Each line is one PR with:
  - `repo`, `number`, `repo_base_sha`, `repo_head_sha`, `record_fingerprint`
  - `pairs`: list of {`comment_index`, `issue_id`, `engine_comment`, `ground_truth`}

## For EACH pair, do this
1. Read the PR's pinned source LOCALLY — do NOT use `gh api`/curl/wget.
   Under the audit dir's `fetched/<repo>_<number>/` (repo slash -> underscore,
   e.g. `fetched/scikit-learn_scikit-learn-34412/`) you have, for that PR:
   `files.json` (changed files), `*.patch*` (diff hunks), and full head files
   named `path__with__double__underscores.head.txt`. Read only the section
   around the cited line (awk/sed), never whole large files.
   If a needed file is genuinely missing there, judge on pair text and note
   it — do NOT fetch from the network.
   FORBIDDEN: any path-membership heuristic (engine path in GT `files` =>
   same/different). Matching the ground truth's changed-file list is NOT
   semantic agreement; most pairs share the file but discuss different
   defects. You must compare the CONCRETE DEFECT each comment asserts.
   Use the exact `repo_head_sha` from the row — NOT today's default branch.
   If a fetch 404s (file deleted/renamed at that ref), that is itself evidence;
   note it, judge on what you can retrieve, and if you cannot verify, use `ambiguous`.
2. Read the `engine_comment` (title+body) and the `ground_truth` (title+description).
3. Decide whether BOTH comments point at the SAME concrete defect/issue in the SAME
   location:
   - `same`       — they identify the same problem (even if worded differently, or
                    one is more specific than the other), grounded in the source.
   - `different`  — they are about genuinely different issues, or the engine claim
                    is refuted/unsupported by the source at head, or same file but a
                    different root cause.
   - `ambiguous`  — you cannot retrieve enough source to decide, or the two overlap
                    only vaguely with no shared concrete defect.
   Be strict: same-file or same-topic is NOT `same` unless the concrete defect matches.

## Output (append-only JSONL, one line per pair)
Write verdicts to the shard's verdicts file (path given in the task). Each line:
```json
{"repo": "...", "number": <int>, "record_fingerprint": "...", "comment_index": <int>, "issue_id": "...", "repo_base_sha": "...", "repo_head_sha": "...", "verdict": "same|different|ambiguous", "evidence": "1-3 sentences quoting the specific source line(s) or refutation that justify the verdict"}
```
- `record_fingerprint`, `comment_index`, `issue_id`, `repo_base_sha`, `repo_head_sha`
  MUST be copied verbatim from the shard row/pair (the validator rejects mismatches).
- `evidence` must be non-empty and cite concrete source (a quoted line, or the fact
  that a symbol/line/guard is/isn't present at the pinned head).
- Every pair in the shard must get exactly one verdict row. No extras.

## Constraints
- Read-only: do NOT edit files, post comments, or make any billing/model calls.
- Do not fabricate source. If you could not fetch it, say so in evidence and use
  `ambiguous`.
- Return a short summary: verdict counts (same/different/ambiguous) and the path you
  wrote.
