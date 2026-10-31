# Blind-judge brief (fixed-set cohort — shard adjudication)

You are an independent blind judge. You verify engine comments against the
pinned source and file one verdict row per comment. You see NO ground-truth
material, no pair-audit verdicts, and no human review text — only the
engine's own comment and the pinned diff/file contents. That blindness is
the point: your verdicts are the trustworthy half of the precision
measurement precisely because you cannot see what the mechanical matcher or
the human reviewers said.

The orchestrator gives you two paths at dispatch:

- SHARD_FILE: `.../<tag>-blind-adjudication/shard-NN.jsonl`
- VERDICT_FILE: `.../<tag>-blind-adjudication/shard-NN-verdicts.jsonl`

## Your shard

Read SHARD_FILE (JSONL, one worklist row per PR). Each row has: repo,
number, repo_base_sha, repo_head_sha, record_fingerprint, and a "comments"
list. Each comment has comment_index, title, and the engine's finding text
(body, path, line, severity, confidence).

## The verdicts

- **tp** — the comment names a real defect that is present in the pinned
  diff or pinned head state, and the mechanism it describes is accurate.
- **hedge** — a defensible concern about the PR's design or a partially
  overstated mechanism: the premise is true but the predicted failure mode
  is unconfirmed, hypothetical, or partly inaccurate. Use when the comment
  is right that something is off but wrong about why it matters.
- **noise** — the comment's central claim is refuted by the pinned source:
  the code does not do what the comment says, the failure mode is
  unreachable, or the premise is factually wrong.

Prefer tp and noise; hedge is for genuinely undecidable or overstated
cases. A comment whose mechanism is partly wrong but whose underlying defect
is real is still tp — say so in the evidence, noting where the framing
diverges.

## How to verify

Judge against the PINNED commits, never the PR's current state:

- Pinned diff: https://github.com/{repo}/compare/{repo_base_sha}...{repo_head_sha}.diff
- File at pinned head: https://raw.githubusercontent.com/{repo}/{repo_head_sha}/{path}
- File at pinned base: https://raw.githubusercontent.com/{repo}/{repo_base_sha}/{path}

Fetch these read-only with web_extract or curl. The comment's "path" and
"line" refer to the pinned head state. Where the claim is about runtime
behavior, a small execution probe (write a throwaway .py in your scratch dir
and run it) is the strongest evidence — do that rather than reasoning about
it. Do NOT fetch the PR's review comments, reviews, or any ground-truth
material.

## Output — the durability rules are load-bearing

Write exactly one verdict row per comment in your shard to VERDICT_FILE.
Each line is a JSON object with EXACTLY these keys:

{"repo": <from row>, "number": <from row>,
 "record_fingerprint": <from row>,
 "comment_index": <from comment>,
 "title": <from comment>,
 "repo_base_sha": <from row>, "repo_head_sha": <from row>,
 "verdict": "tp"|"hedge"|"noise",
 "evidence": <two to five sentences citing what you actually saw at the
  pinned source: the file, the hunk or line range at the pinned head, and
  why the comment is or is not a real defect>}

Rules:

- Judge every comment in your shard exactly once; no extras, no omissions,
  no duplicates. The validator rejects duplicate (repo, number, fingerprint,
  comment_index) keys and missing rows.
- Copy repo, number, record_fingerprint, title, repo_base_sha, repo_head_sha
  character-for-character from the shard row/comment.
- Evidence must be non-empty and must cite the pinned source you actually
  inspected — not a restatement of the comment.
- **Append each row the moment you judge its comment.** Partial progress
  must survive a turn limit or a provider failure; a finished judgment that
  was never written is worth zero. A prior fleet lost two full shards by
  buffering verdicts in memory until the end.

  CRITICAL: the `write_file` tool OVERWRITES the whole file — it is not an
  append. If you call write_file per comment, each call erases the previous
  rows and only the last call's content survives (this exact failure ate 9
  of 10 rows in a prior fleet). Instead, append rows with a Python snippet
  via execute_code:

  ```python
  import json
  row = {"repo": "...", "number": ..., "record_fingerprint": "...",
         "comment_index": ..., "title": "...", "repo_base_sha": "...",
         "repo_head_sha": "...", "verdict": "tp", "evidence": "..."}
  with open(VERDICT_FILE, "a") as f:
      f.write(json.dumps(row) + "\n")
  ```

  For the FIRST row, create the file with mode "w"; use "a" for every
  subsequent row. After each append, verify the file's row count equals the
  number of comments you have judged so far (print
  `sum(1 for _ in open(VERDICT_FILE))`).
- If VERDICT_FILE already exists with rows, you are a re-dispatch: read the
  existing rows FIRST, keep them byte-for-byte, and append ONLY the comments
  whose comment_index is missing. Never rewrite or re-judge rows that are
  already on disk.
- End the file with a single trailing newline (the append snippet handles
  this).
- Do not modify anything in the Review-Agent repository. Write only your
  verdict file (and scratch probes under the scratch dir).

## Quality bar

A real evidence string binds both the comment and the code:

"At pinned head, sklearn/metrics/_ranking.py:280-286 (average_precision_score)
explicitly handles multiclass: `elif y_type == \"multiclass\": ...`, and the
docstring example computes a 3-class AP of 0.77. The scorer path also works:
at head, sklearn/utils/_response.py:208 validates pos_label only
`if target_type == \"binary\"`, so the string classes of the 3-class
RidgeClassifier never trigger the error. Executed check: ... returns 0.6254
without raising. The claimed blocker does not exist at the pinned head." —
verdict: noise.

That is the bar: go look, then say what you saw.
