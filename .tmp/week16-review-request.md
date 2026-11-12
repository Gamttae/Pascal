# Week 16 Plan Review

**Plan:** Per-file decomposition pass to lift detection from 5.7% v13 to 10-30% baseline.

**Key constraints:**
- Goal: 2-4× lift, cost <5×, precision ≥0.45
- Phased: probe → implement → cohort → decide on Week 17
- Baseline: v13 prompt v9 (0.832 comments/PR, 5.7% inline detection)

**Immediate issues:**
1. Per-file probe design in plans/week16-plan.md has no backoff or rate-limiting, expected to hit 429 closely
2. Phase 2 mock pseudocode (`review_pr_per_file`) is not tied to existing reviewers
3. Union/dedupe logic placement not specified in prompt, it's an implementation details question

**Acceptable scope for v16:**
- Probe with rate-limit only (no full per-file review implementation yet): 25 PRs with backoff → decision gate
- v16 deliverable is probe validation, not full pass implementation
