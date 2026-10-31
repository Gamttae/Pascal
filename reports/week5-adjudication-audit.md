# Week 5 adjudication-quality audit (seed 505) — persistent record

Sampling: `random.seed(505)`; stratified blind draw of 16 of 172
`week5-prompt-evidence-repo-context-v1` blind verdicts (9 noise, 5 tp,
2 hedge); independent draw of 8 of 112 matched-pair verdicts. The
sampled rows are reproduced verbatim below, so the comparison stays
re-derivable from this file plus the original verdicts (preserved under
`superseded-boilerplate/` once Track A re-adjudicates). Judges: fresh
agents, strict quoted-evidence rubric (`AUDIT-BRIEF.md` in the same
iteration dir), pinned-head `gh api` verification. NOTE: the audit
shards carried `orig_verdict` (a leak the judges flagged); they judged
from source regardless, and anchoring bias runs TOWARD agreeing, so the
flip counts below are conservative.

## Blind flip matrix (original -> independent audit)

| original \ audit | tp | hedge | noise |
|---|---|---|---|
| tp | 4 | 0 | 1 |
| hedge | 1 | 0 | 1 |
| noise | 7 | 0 | 2 |

Flipped: 10/16. Direction: noise->tp dominates — the
Week-5 judge batch OVER-labeled noise, so its true precision was
understated and noise overstated. Its gate report is unusable as a
quality claim; the arm is unevaluable pending Track A.

## Blind audit rows (verbatim)

| PR | idx | original | audit | evidence (audit) |
|---|---|---|---|---|
| kedro-org/kedro#5328 | 0 | noise | tp | f-5328-preview_contract.py:36 `        json.dumps(data)` inside assert_json_value (no allow_nan=False), reached by JsonPreview.__post_init__ -> assert_json_value(self.content, "$.content"), and the fi |
| kedro-org/kedro#5524 | 0 | noise | tp | f-5524-session.md:61 (a + line of this diff) says "creates a `KedroServiceSession` object as a context manager ... The session automatically closes after exit", but the example it introduces at f-5524 |
| kedro-org/kedro#5583 | 0 | noise | tp | f-5583-service_session.py:163 `pipelines.set_requested(pipeline_names or None)` on the module-level singleton (`pipelines = _ProjectPipelines()`, f-5583-project_init.py:400) and the only reset is insi |
| kedro-org/kedro#5544 | 2 | noise | tp | f-5544-bootstrap_env.sh:273 `PY_FOR_VENV="$(command -v "python$PYTHON_VERSION" // command -v python3 // command -v python)"` is followed only by an empty check (274-277) and `"$PY_FOR_VENV" -m venv "$ |
| kedro-org/kedro#5649 | 1 | noise | tp | Line 100 catches only SystemExit; non-SystemExit exceptions are logged at debug level but pipeline_file.write_text at line 114 proceeds, assuming the pipeline directory exists even when creation faile |
| pandas-dev/pandas#68927 | 0 | noise | tp | Lines 166-171 convert 0-dim arrays to scalars via item_from_zerodim and reset a_is_ndarray/b_is_ndarray; line 300's np.isclose block can never execute because both operands are no longer ndarrays afte |
| kedro-org/kedro#5561 | 0 | noise | tp | Line 284 uses deduplication key (check_id, path, start.line) but different rulesets emit different check_ids (e.g., semgrep-audit vs python.lang.security.audit), so the same code location flagged by m |
| psf/requests#6662 | 0 | noise | noise | Refuted: `openssl req -new ... -config cert.cnf` and the Makefile's `x509 -req -extfile cert.cnf -extensions v3_ca` both exit 0 on OpenSSL 3.6.4 despite `DNS.1 = *.localhost` / `DNS.1 = localhost` (ce |
| pytest-dev/pytest#15011 | 0 | noise | noise | Refuted: `-k` reads only `function_obj.__dict__` (src/_pytest/mark/__init__.py:207 `for name in function_obj.__dict__`), and `cache_clear`/`cache_info` are class-level methods of `functools._lru_cache |
| directus/directus#27954 | 0 | tp | tp | convert-json-path.ts:23 `if (Number.isInteger(num) && num >= 0 && String(num) === part)` now rewrites every numeric segment to `$[N]` and sqlite.ts:97 replaced `'$' + options.jsonPath` with `convertTo |
| apache/airflow#74549 | 1 | tp | noise | Refuted as unreachable: build_docs.py:496 `if len(packages_to_build) > 1 and autobuild:` exits (line 498 `sys.exit(1)`) and line 504-509 forces `jobs = 1` when exactly one package is built, so the new |
| apache/airflow#71477 | 0 | tp | tp | docs_guides.py:130 `title = line.strip()` with the next-line check `if len(underline) >= len(title) and _is_adornment(underline)` has no column-0 or transition guard, and running the head code reprodu |
| astral-sh/ruff#28725 | 0 | tp | tp | ruff_callable.rs:870-884 has bind_self without is_dunder_paramspec guard; callers (method.rs:262, class.rs:2458) call bind_self unconditionally, which would incorrectly mark DunderParamSpec callables  |
| pytest-dev/pytest#10927 | 0 | tp | tp | Line 65 has arrow union syntax without future import annotations, but the GitHub action uses python-version 3.8 where X/Y raises TypeError, so the script crashes on every scheduled run. |
| zulip/zulip#37256 | 0 | hedge | noise | Template line 33 has class="loading-indicator", so $container.find(".loading-indicator") matches; selector is correct. |
| scikit-learn/scikit-learn#27058 | 0 | hedge | tp | Line 245-247 records metadata under method name predict_proba instead of decision_function, causing any test checking check_recorded_metadata(obj, "decision_function", ...) to fail. |

## Pair re-audit rows (independent; W5 pair audit confirmed)

| PR | idx | audit | evidence |
|---|---|---|---|
| astral-sh/ruff#29032 | 0 | different | astral-sh/ruff/29032-comment0 and astral-sh/ruff/29032-gt428: AI claims typeshed types being used as generic is a correctness bug; GT asks if using typeshed types was deliberate, not flagging the same |
| directus/directus#28088 | 0 | different | directus/directus/28088-comment0 and directus/directus/28088-gt0: AI flags closing PR for non-success conclusions; GT flags label name drift between env var and inlined string. |
| zulip/zulip#39754 | 0 | different | zulip/zulip/39754-comment0 and zulip/zulip/39754-gt0: AI flags conditional gating bug on inline_url_embed_preview flag; GT flags confusing use of media_url and proposes typed model refactor. |
| golangci/golangci-lint#1383 | 0 | different | golangci/golangci-lint/1383-comment0 and golangci/golangci-lint/1383-gt0: AI flags version metadata loss from Docker build; GT flags install path choice (/usr/bin). |
| directus/directus#28283 | 0 | different | AI flags stale validRichTexts on reload when new bundle has zero richtexts (early return at line 52 skips clearing module-level validRichTexts). GT questions whether the validator code path is needed  |
| kedro-org/kedro#5296 | 0 | different | AI flags line 268's list(set(pipelines)) discarding order and causing nondeterminism. GT discusses whether pipeline runs should share one session vs one per run. Different actionable issues (code orde |
| rust-lang/cargo#15684 | 0 | different | AI flags line 311 warnings emitted inside loop causing duplicates with feature-unification=package. GT at line 270 is about expected entry counts for feature caching. Different issues (warning duplica |
| kedro-org/kedro#5640 | 0 | different | AI flags _find_reload_kedro_params_end (line 102-112) failing to handle unbalanced quotes, absorbing trailing args. GT flags _PARAM_ITEM_QUOTED substitution (line 100) re-wrapping double-quotes incorr |

