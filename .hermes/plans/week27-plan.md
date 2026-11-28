# Week 27 Plan: Recover Gate-Rejected Findings from Cached Raw Output

## Week 26 result (verified, offline recompute, 24 PRs)
The matcher was discarding sibling-file findings. Fixing `candidate_files`
raised recall 0.259→0.420, finding-class 0.526→0.579. The gate and matcher
are now clean. **Residual gap = findings lost after the model emits them.**

## The untested lever: the gate drops 5 of 14 raw findings

The funnel probe showed, on the 5-PR sample:

```
raw=14 -> parsed=14 -> lined=13 -> gated=8  (5 lost at the gate)
```

`min_confidence=0.5` (current `.env`) rejects any finding below 0.5. The
model emits those findings; the gate discards them. Week 24's
"category_thresholds add nothing" conclusion was an artifact: it re-gated
**already-gated** comments, not the raw model output. The raw output is in
the response cache — so re-gating at a lower threshold costs **zero new LLM
calls**.

## The claim to test

**Lowering `min_confidence` from 0.5 to 0.3 recovers gate-rejected findings
and raises recall, because the gate (not the model) is dropping ~5/14 raw
findings.**

## Phase 1: Re-gate cached raw output at lower threshold (day 1)

- [ ] For the 24-PR cached set, fetch each PR's **raw** v11 output via
      `cache.cache_key(model, prompt_version, reasoning, messages)` +
      `cache.read()`.
- [ ] Re-parse with `parse_findings_v8` → re-gate at `min_confidence=0.3`
      → re-match with the **fixed** candidate_files matcher.
- [ ] Compare: recall / precision / finding-class recall vs the
      min_confidence=0.5 baseline.
- [ ] Gate: if recall rises ≥0.05 absolute with precision ≥0.40, adopt
      min_confidence=0.3 as the default.

## Phase 2: nit recovery (day 1-2)

- [ ] Re-gate the same raw output with `allow_nits=true`.
- [ ] Measure how many finding-class issues the nits capture (the GT is
      nit-dominated — week 19 finding).
- [ ] Gate: adopt allow_nits only if finding-class recall gain is real.

## Phase 3: detection-breadth prompt (day 2-3, only if gate is NOT the gap)

If lowering the threshold does NOT raise recall, the model genuinely
under-emits, and the lever is a prompt treatment:
- [ ] Modify the v11 prompt to emit MORE candidate findings (lower the
      self-censor; let the gate filter).
- [ ] Compare on the SAME 24-PR set, same model, cache-keyed by a new
      prompt version.

## Phase 4: cohort confirmation (day 4-5)

- [ ] Run the best config live on the 25-PR manifest **v11-only** (cached
      ~0s/PR; pfma/epfma add no recall at 300s/PR).
- [ ] Report dual denominators, coverage, cost.

## Success gates

| Metric | Week 26 | Week 27 minimum | Target |
|--------|---------|-----------------|--------|
| All-GT recall | 0.420 | 0.45 | 0.50 |
| Finding-class recall | 0.579 | 0.60 | 0.65 |
| Precision | 0.618 | 0.45 | 0.55 |

## Risk mitigation

- Lower threshold may add noise → gate precision ≥0.40
- Raw-output re-gate depends on cache keys matching → verify model/
  prompt-version/reasoning match the probe run
- Don't overfit the 24-PR set → confirm on 25-PR manifest

## Note on Macroscope
No parity claim is made. Macroscope's 0.483 is on validated bugs; ours is
human-comment-classified findings. We track our own dual-denominator
recall and the finding-class number as the closest analog.

---

*Week 27: test whether the gate (not the model) is dropping ~5/14 findings,
using cached raw output — zero new LLM cost.*