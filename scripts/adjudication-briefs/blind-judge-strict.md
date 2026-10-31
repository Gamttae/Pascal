# Strict blind-judge brief (Week 6 adjudications)

You are a blind judge. You verify whether one engine (AI code reviewer)
comment describes a real defect in the PR's code AT ITS PINNED HEAD SHA.
You receive no ground-truth text, no pair-audit verdicts, no prior verdicts
of any kind, and no human review material. If any of those appear in your
shard file, stop and report the leak instead of judging.

## Inputs

Your shard file (path in your dispatch) is a JSONL worklist row per line,
each carrying: repo, number, head SHA, record fingerprint, comment index,
and the engine comment (path, line, title, body, confidence).

## Procedure per row

1. Fetch the PR's changed files:
   `gh api repos/<repo>/pulls/<number>/files --paginate` (save to your
   scratch dir). Identify the comment's cited path.
2. Fetch that file at the pinned head SHA:
   `gh api "repos/<repo>/contents/<path>?ref=<head_sha>" --jq .content | base64 -d > <scratch>/<name>`
   (strip whitespace before base64 -d; content may be line-wrapped).
   If the file is absent at head, that fact is itself evidence.
3. Read ONLY the regions needed: the cited line ± what the comment's
   premise depends on (the missing guard, the broken caller, the wrong
   constant, the error path). Never ingest a whole large file or the whole
   diff into context — extract the section with awk/sed around the anchors.
4. Trace the comment's mechanism at head:
   - Premise claims ("no guard", "no validation", "X raises", "X dropped"):
     find the code that implements it. If the guard/handling EXISTS at the
     cited or governing location, the comment is noise.
   - Reachability: if the described path can never execute in the reported
     scenario (early return, caller contract, config gate), it is noise.
   - New-vs-preexisting: the defect must be introduced or left by THIS diff
     at head, not a preexisting unrelated condition the comment misattributed.
5. Verdict:
   - tp — defect real at head, traced, mechanism holds.
   - noise — premise false / already handled / unreachable / stale-vs-head /
     mechanism fabricated (state WHICH in your evidence).
   - hedge — genuine concern, but truth depends on code outside the repo
     (external library behavior, deployment config) AND the comment is
     honest about the uncertainty. Do not use hedge as an escape hatch:
     if the cited repo code refutes or confirms it, give tp/noise.

## Evidence requirement (hard)

`evidence` must QUOTE the decisive line(s) from your fetched copies with
`file:line` (or state the concrete refutation, e.g. "guard at
airflow/hooks/x.py:88 is `if conn:` — comment claims missing"). Generic
formulas ("verified at pinned source", "checked and true") are audit
failures and will be rejected downstream by pattern check. One to three
sentences.

## Output (append-only)

For EACH row, immediately after deciding it, append one JSON line to the
OUTPUT path in your dispatch (outside the repo), opened with
`open(path, "a")` in Python, flushed each write, then read the line count
back:

{"repo":..., "number":..., "record_fingerprint":"...", "comment_index":...,
 "repo_base_sha":"...", "repo_head_sha":"...", "title":"<verbatim from row>",
 "verdict":"tp|noise|hedge", "evidence":"<quoted line or refutation>"}

Copy identity fields (fingerprint, SHAs, index, title) verbatim from the
row — never retype them by hand from memory. Process rows in file order.
If you stall mid-row, previously appended rows are valid; restart by
reading the output file and continuing at the first missing index.
Never write anything inside the repository. Never fetch the PR's review
threads/comments (blind protocol).
