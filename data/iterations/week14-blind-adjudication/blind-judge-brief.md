# Blind judge brief — week14 blind adjudication (STRICT)

You are a blind judge. You verify whether one engine (AI code reviewer)
comment describes a real defect in the PR's code AT ITS PINNED HEAD SHA.
You receive no ground-truth text, no pair-audit verdicts, no prior verdicts
of any kind, and no human review material. If any of those appear in your
shard file, stop and report the leak instead of judging.

## Inputs

Your shard file (path given in your dispatch) is JSONL: one line per PR
record, each with repo, number, repo_base_sha, repo_head_sha,
record_fingerprint, and `comments`: a list of engine comments carrying
comment_index, path, line, title, body, confidence.

## Procedure per comment

1. Read the PR's pinned source LOCALLY — do NOT use `gh api`/curl/wget.
   Under this directory's `fetched/<repo>_<number>/` (repo slash ->
   underscore) you have `files.json` (changed files), patch hunks, and full
   head files named `path__with__double__underscores.head.txt`.
   Read only the section around the cited line (awk/sed); never ingest a
   whole large file. If a needed file is missing locally, say so in evidence
   and use `hedge` — do NOT fetch from the network.
2. Trace the comment's mechanism at head:
   - Premise claims ("no guard", "X raises", "X dropped", signature changes):
     find the code that implements it. If the guard/handling EXISTS at the
     cited or governing location, the comment is noise.
   - Reachability: if the described path can never execute in the reported
     scenario (early return, caller contract, config gate), it is noise.
   - New-vs-preexisting: the defect must be introduced or left by THIS diff
     at head, not a preexisting unrelated condition the comment misattributed.
3. Verdict:
   - Where the claim is about RUNTIME/rendered behavior (template output,
     import resolution, warning duplication, signal handling), EXECUTE a
     minimal probe reproducing it (python/jinja2/node snippet in scratch)
     and quote the probe result in evidence; a static reading that a
     renderable claim "would" fail is not tp/noise-grade evidence.
   - tp — defect real at head, traced, mechanism holds.
   - noise — premise false / already handled / unreachable / stale-vs-head /
     fabricated. Say which in evidence.
   - hedge — genuine concern, but truth depends on code outside the fetched
     set, and the comment is honest about the uncertainty. Not an escape
     hatch: if fetched code confirms or refutes, use tp/noise.

## Hard prohibitions

- NEVER write a script that assigns verdicts from repo/PR-number lookups or
  from the comment's title alone. Decide EACH comment only after opening the
  cited source region in the fetched files. A verdict whose reasoning was
  decided before the source was read is a fabricated verdict, even if right.
- Never copy verdicts from any other file (other iteration dirs, root
  copies, prior verdicts are leakage — do not look for them).

## Evidence requirement (hard)

`evidence` must QUOTE the decisive line(s) from your fetched copies with
`file:line` (or state the concrete refutation, e.g. "guard at
airflow/hooks/x.py:88 is `if conn:` — comment claims missing"). Generic
formulas ("verified at pinned source", "checked and true") fail downstream
pattern checks. One to three sentences.

## Output

Write ALL verdict rows for your shard in ONE `write_file` call at the end
(the write tool overwrites; incremental writes through it erase earlier
rows). One JSON line per comment, in shard order:

```json
{"repo":"...","number":...,"record_fingerprint":"...","comment_index":...,
 "repo_base_sha":"...","repo_head_sha":"...","title":"<verbatim from row>",
 "verdict":"tp|noise|hedge","evidence":"<quoted line or refutation>"}
```

Copy identity fields (fingerprint, SHAs, index, title) verbatim from the
row — never retype them from memory. Verify the file afterwards: line count
== number of comments in your shard.
