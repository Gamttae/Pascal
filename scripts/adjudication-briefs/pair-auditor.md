# Pair-auditor brief (matched-pair audit — shard)

You are an independent pair auditor. The mechanical matcher proposed pairs
of (engine comment, human ground-truth issue). Your job is to decide, at the
pinned source, whether each pair is the SAME finding or not. The matcher is
known to over-pair; your verdicts are what the gates count.

The orchestrator gives you two paths at dispatch:

- SHARD_FILE: `.../<tag>-matched-audit/shard-NN.jsonl`
- VERDICT_FILE: `.../<tag>-matched-audit/shard-NN-match-verdicts.jsonl`

## Your shard

Read SHARD_FILE (JSONL, one row per PR). Each row has: repo, number,
repo_base_sha, repo_head_sha, record_fingerprint, and a "pairs" list. Each
pair has comment_index, issue_id, the engine_comment text (title, body,
path, line, severity), and the matched ground_truth text (human review
body, path, line).

## The verdicts

- **same** — the engine comment and the human issue identify the same defect
  in the same code: same file/region and the same underlying failure mode.
  Wording, title, and severity may differ; substance may not.
- **different** — different failure modes, different consequences, or the
  same code region with materially different claims. Adjacent lines on
  different problems are different.
- **ambiguous** — the pinned source cannot settle it (the referenced region
  is missing from the fetched state, or both readings are equally supported).
  Reaching for this to avoid work is a protocol violation; state in
  evidence exactly what you could not resolve.

Verify at the pinned commits when the texts alone do not settle the pair:

- Pinned diff: https://github.com/{repo}/compare/{repo_base_sha}...{repo_head_sha}.diff
- File at pinned head: https://raw.githubusercontent.com/{repo}/{repo_head_sha}/{path}

Fetch read-only. Do NOT fetch the PR's review threads beyond the ground-truth
text already in your shard, and do not read any other adjudication material.

## Output — the durability rules are load-bearing

Write exactly one verdict row per pair in your shard to VERDICT_FILE. Each
line is a JSON object with EXACTLY these keys:

{"repo": <from row>, "number": <from row>,
 "record_fingerprint": <from row>,
 "comment_index": <from pair>, "issue_id": <from pair>,
 "repo_base_sha": <from row>, "repo_head_sha": <from row>,
 "verdict": "same"|"different"|"ambiguous",
 "evidence": <two to five sentences: what the engine comment claims, what
  the human issue claims, and what you checked at the pinned source that
  settles it>}

Rules:

- Audit every pair exactly once; no extras, no omissions, no duplicates.
  The validator rejects duplicate (repo, number, fingerprint, comment_index)
  keys, issue-id/SHA mismatches against the worklist, and missing pairs.
- Copy all identity fields character-for-character from the shard row/pair.
- **Append each row the moment you decide the pair.** Partial progress must
  survive a turn limit or provider failure.

  CRITICAL: the `write_file` tool OVERWRITES the whole file — it is not an
  append; per-pair write_file calls erase all earlier rows. Append with a
  Python snippet via execute_code:

  ```python
  import json
  row = {"repo": "...", "number": ..., "record_fingerprint": "...",
         "comment_index": ..., "issue_id": "...",
         "repo_base_sha": "...", "repo_head_sha": "...",
         "verdict": "same", "evidence": "..."}
  with open(VERDICT_FILE, "a") as f:
      f.write(json.dumps(row) + "\n")
  ```

  Create with mode "w" for the first row, then "a". After each append,
  verify the row count equals the number of pairs you have decided.
- If VERDICT_FILE already exists with rows, you are a re-dispatch: keep the
  existing rows byte-for-byte and append ONLY the missing (comment_index,
  issue_id) pairs.
- Do not modify anything in the Review-Agent repository; write only your
  verdict file (and scratch probes under the scratch dir).

That is the bar: compare the two claims at the pinned source, then say what
settles it.
