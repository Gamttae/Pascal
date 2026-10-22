# Review-Agent — precision-first AI code review spike

## Goal

Build a standalone, self-hosted review engine in `~/Downloads/Projects/Review-Agent` whose entire design axis is precision (few, high-confidence, actionable comments), and prove that precision on a real benchmark: the merged PRs of spx-forecaster scored against the human reviewer findings documented in PR #44, iterating until the bar in "Tests / validation" is met.

## Current context / assumptions

Repo facts (verified this session):

- Local folder `~/Downloads/Projects/spx-forecaster`, GitHub remote `alexyaoyang/Olympus` (`git@github.com:alexyaoyang/Olympus.git`). All `gh` commands below use `--repo alexyaoyang/Olympus`.
- `gh` is authenticated as `alexyaoyang` with `repo` scope — the spike reuses that auth; no tokens in code.
- ~29 PRs. PRs #43/#44 are open; #1–#42 minus gaps are merged.
- Past PRs carry almost NO inline review comments (only PR #39 has 2). Raw review comments are therefore NOT usable ground truth.
- Instead, PR #44 ("fix: address severity-critical and medium findings from post-merge reviews of PRs #39-#41") contains a structured enumeration of 12 human reviewer findings in its body, and its diff is the fix. That is the ground truth:

| PR | Finding IDs | Severity |
|---|---|---|
| #40 | D1, D2 | critical (data loss) |
| #39 | D1 | critical |
| #41 | D1 | critical |
| #39 | D2/D3, D4, D5, D6, D7 | medium |
| #41 | D2/D3 | medium |
| #39 | inline P2 comment on `orchestrator/runner.py` | inline |

- Diff sizes: PR #39 ≈ 2,641 lines / 38 files; #40 ≈ 4,590 / 28; #41 ≈ 3,502 / 21; #44 ≈ 847 / 13. Patches are capped at 400 lines/file at ingest, so one full eval ≈ 3 PR calls of ~10–20K tokens — a few cents on a cheap model.

Environment facts:

- Python 3.12.2 on the machine; `uv` exists but plain `venv` is used (fewest assumptions).
- The user's LLM setup (from spx-forecaster's config.py): OpenRouter base `https://openrouter.ai/api/v1`, cheap model `z-ai/glm-5.3-flash`, alternative `deepseek/deepseek-v4.1-flash`. The spike mirrors those env-var names so the same key works.
- **Operational gotcha (documented in spx-forecaster AGENTS.md and PR #44):** the Hermes runtime leaks its own `site-packages` via `PYTHONPATH` and shadows local venvs. Every command below starts with `unset PYTHONPATH`. Do not skip this.
- Benchmark PRs are #39, #40, #41; summary/ground-truth PR is #44. PR #42 is excluded (no ground truth) but can be run as a blind demo.

## Architecture / proposed approach

Three layers, each one module, all pure-Python + the `openai` SDK: `ingest/` pulls PRs from GitHub via the `gh` CLI into JSONL; `engine/` turns one PR into a gated list of `Comment`s (prompt → model → tolerant parse → **precision gate** → dedupe → sort); `eval/` turns PR #44's review-summary body + its diff into ground-truth issues, matches engine comments against them, and reports precision/recall metrics plus a pass/fail bar.

The precision gate (`engine/gate.py`) is the heart of the spike: a deterministic confidence floor, nit suppression, and dedupe applied AFTER the model and BEFORE anything is reported — so eval numbers only ever describe what a human would actually see. LLM responses are cached on disk keyed by (model, prompt version, messages), so threshold sweeps and gate changes cost zero API calls; bumping `PROMPT_VERSION` or swapping models invalidates the cache automatically. Nothing is imported from spx-forecaster — the spike is standalone by design (it reads that repo only through `gh`).

```
Review-Agent/
├── conftest.py            # empty; puts repo root on sys.path for tests
├── requirements.txt       # pytest, openai
├── pytest.ini
├── .gitignore             # .env, .venv/, data/, __pycache__/
├── .env.example           # REVIEW_* env names mirroring spx-forecaster config.py
├── engine/
│   ├── config.py          # .env + env loading, Settings dataclass
│   ├── schema.py          # Comment dataclass
│   ├── gate.py            # THE precision gate: confidence floor, nit suppression, dedupe
│   ├── prompt.py          # system prompt (PROMPT_VERSION) + message builder
│   ├── client.py          # OpenAI-compatible call + data/cache/ response cache
│   └── reviewer.py        # review_pr(): prompt → model → parse → gate → sorted
├── ingest/
│   └── pull_requests.py   # gh CLI → data/prs.jsonl (cleaned files + line comments)
├── eval/
│   ├── ground_truth.py    # PR #44 body → GroundTruthIssue list (+ inline comments)
│   ├── match.py           # comment ↔ issue matching (candidate file + shared tokens/line)
│   ├── metrics.py         # precision/recall/nits/critical + the bar
│   └── run.py             # end-to-end CLI: reviews PRs, writes report + iteration log
├── data/                  # gitignored: prs.jsonl + cache/
└── reports/               # committed: eval-*.md + iteration-log.md
```

## Step-by-step tasks

Every code task follows TDD: write the test file, run it and see it fail (module doesn't exist yet), create the implementation, run again and see it pass, commit. Expected outputs below are exact for the tests as written. All commands run from `~/Downloads/Projects/Review-Agent`.

### Task 0 — Scaffold (no tests)

```bash
mkdir -p ~/Downloads/Projects/Review-Agent
cd ~/Downloads/Projects/Review-Agent
git init
python3 -m venv .venv
unset PYTHONPATH
.venv/bin/pip install -r requirements.txt   # after writing it below
.venv/bin/python -c "import openai, pytest; print('deps ok')"
```

Expected: `deps ok`.

Create these files:

`requirements.txt`:
```
pytest>=8.0
openai>=1.40
```

`pytest.ini`:
```ini
[pytest]
testpaths = tests
```

`conftest.py` (repo root):
```python
# Marks the repo root for pytest's sys.path insertion (prepend import mode),
# so `import engine` works from tests/ without installing a package.
```

`.gitignore`:
```
.env
.venv/
data/
__pycache__/
.pytest_cache/
.hermes/
```

`.env.example`:
```
# Copy to .env and fill in. .env is gitignored — never commit real keys.
# These names mirror spx-forecaster's config.py so you can copy the same
# values from that project's .env.
REVIEW_BASE_URL=https://openrouter.ai/api/v1
REVIEW_API_KEY=
REVIEW_MODEL=z-ai/glm-5.3-flash
# Precision gate (CLI flags override these):
REVIEW_MIN_CONFIDENCE=0.7
REVIEW_ALLOW_NITS=false
```

`README.md`:
```markdown
# Review-Agent

Precision-first AI code review spike. Reviews merged PRs of
`alexyaoyang/Olympus` (the spx-forecaster repo) against the human reviewer
findings documented in PR #44, and iterates until the bar in
`reports/iteration-log.md` is met.

## Run

```bash
unset PYTHONPATH
.venv/bin/python -m ingest.pull_requests --repo alexyaoyang/Olympus --prs 39,40,41,44
.venv/bin/python -m eval.run --change "baseline"
```

## Layout

- `engine/` — prompt → model → precision gate → comments
- `ingest/` — gh CLI → data/prs.jsonl
- `eval/` — ground truth (PR #44), matching, metrics, the bar
```

Empty package markers: `engine/__init__.py`, `ingest/__init__.py`, `eval/__init__.py` (create each as an empty file).

Verify + commit:
```bash
unset PYTHONPATH && .venv/bin/python -m pytest -q
```
Expected: `no tests ran in 0.01s` (exit code 5 — fine, no tests yet).

```bash
git add -A && git commit -m "chore: scaffold review-agent spike (venv, pytest, env)"
```

### Task 1 — engine/config.py

`tests/test_config.py`:
```python
"""TDD for engine.config: .env loading and explicit-arg override."""
import os

from engine.config import Settings, load_dotenv


def test_load_dotenv_reads_file_without_overriding_env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text(
        "# comment\nREVIEW_BASE_URL=https://example.invalid/v1\nREVIEW_MODEL=from-dotenv\n"
    )
    monkeypatch.setenv("REVIEW_MODEL", "from-real-env")
    load_dotenv()
    assert os.environ["REVIEW_BASE_URL"] == "https://example.invalid/v1"
    assert os.environ["REVIEW_MODEL"] == "from-real-env"  # real env wins


def test_load_dotenv_missing_file_is_noop(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("REVIEW_BASE_URL", raising=False)
    load_dotenv()
    assert "REVIEW_BASE_URL" not in os.environ


def test_settings_defaults_and_override(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for var in ("REVIEW_BASE_URL", "REVIEW_API_KEY", "REVIEW_MODEL",
                "REVIEW_MIN_CONFIDENCE", "REVIEW_ALLOW_NITS"):
        monkeypatch.delenv(var, raising=False)
    s = Settings.from_env()
    assert s.base_url == "https://openrouter.ai/api/v1"
    assert s.model == "z-ai/glm-5.3-flash"
    assert s.min_confidence == 0.7
    assert s.allow_nits is False
    s2 = Settings.from_env(model="m", min_confidence=0.9, allow_nits=True)
    assert (s2.model, s2.min_confidence, s2.allow_nits) == ("m", 0.9, True)
```

Run (expect FAIL):
```bash
unset PYTHONPATH && .venv/bin/python -m pytest tests/test_config.py -q
```
Expected: `E   ModuleNotFoundError: No module named 'engine'`

Create `engine/config.py`:
```python
"""Runtime configuration for the review spike.

Loads a plain KEY=VALUE .env (no shell semantics) into os.environ without
overwriting real environment variables, then resolves settings. The API key
is never logged or printed.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "z-ai/glm-5.3-flash"


def load_dotenv(path: str | Path = ".env") -> None:
    """Load KEY=VALUE lines from .env into os.environ. Real env wins."""
    p = Path(path)
    if not p.exists():
        return
    for raw in p.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key.strip(), value)


@dataclass(frozen=True)
class Settings:
    """Everything one review run needs. Explicit args override env/.env."""

    base_url: str
    api_key: str
    model: str
    min_confidence: float
    allow_nits: bool

    @classmethod
    def from_env(
        cls,
        model: str | None = None,
        min_confidence: float | None = None,
        allow_nits: bool | None = None,
    ) -> "Settings":
        load_dotenv()
        return cls(
            base_url=os.environ.get("REVIEW_BASE_URL") or DEFAULT_BASE_URL,
            api_key=os.environ.get("REVIEW_API_KEY") or os.environ.get("OPENROUTER_API_KEY") or "",
            model=model or os.environ.get("REVIEW_MODEL") or DEFAULT_MODEL,
            min_confidence=(
                min_confidence
                if min_confidence is not None
                else float(os.environ.get("REVIEW_MIN_CONFIDENCE", "0.7"))
            ),
            allow_nits=(
                allow_nits
                if allow_nits is not None
                else os.environ.get("REVIEW_ALLOW_NITS", "false").lower() == "true"
            ),
        )
```

Run (expect PASS):
```bash
unset PYTHONPATH && .venv/bin/python -m pytest tests/test_config.py -q
```
Expected: `3 passed in 0.05s`

```bash
git add -A && git commit -m "feat(engine): settings with .env loading and CLI overrides"
```

### Task 2 — engine/schema.py

`tests/test_schema.py`:
```python
"""TDD for engine.schema: construction and ordering."""
from engine.schema import Comment, SEVERITIES


def _c(**kw):
    base = dict(path="a.py", line=10, severity="minor", category="correctness",
                title="t", body="b", confidence=0.8)
    base.update(kw)
    return Comment(**base)


def test_sort_key_orders_by_severity_then_confidence():
    blocker = _c(severity="blocker", confidence=0.71, path="z.py", line=1)
    minor_hi = _c(severity="minor", confidence=0.95, path="a.py", line=1)
    minor_lo = _c(severity="minor", confidence=0.80, path="a.py", line=1)
    ordered = sorted([minor_lo, blocker, minor_hi], key=lambda c: c.sort_key())
    assert ordered == [blocker, minor_hi, minor_lo]


def test_unknown_severity_sorts_last():
    weird = _c(severity="whatever", confidence=1.0)
    minor = _c(severity="minor", confidence=0.5)
    assert sorted([weird, minor], key=lambda c: c.sort_key()) == [minor, weird]
```

Run (expect FAIL): `.venv/bin/python -m pytest tests/test_schema.py -q` → `E   ModuleNotFoundError: No module named 'engine.schema'`

Create `engine/schema.py`:
```python
"""The one type the whole spike passes around: a review comment."""
from __future__ import annotations

from dataclasses import dataclass

SEVERITIES = ("blocker", "major", "minor", "nit")


@dataclass(frozen=True)
class Comment:
    """A single finding the engine wants to post on a PR.

    line is the new-side line number in the PR diff (0 when unknown).
    confidence is the model's own 0..1 self-assessment; the gate enforces it.
    """

    path: str
    line: int
    severity: str
    category: str
    title: str
    body: str
    confidence: float

    def sort_key(self) -> tuple:
        """Blockers first, then by confidence, then stable by location."""
        rank = SEVERITIES.index(self.severity) if self.severity in SEVERITIES else len(SEVERITIES)
        return (rank, -self.confidence, self.path, self.line)
```

Run (expect PASS): `.venv/bin/python -m pytest tests/test_schema.py -q` → `2 passed in 0.03s`

```bash
git add -A && git commit -m "feat(engine): Comment schema with severity-ordered sort key"
```

### Task 3 — engine/gate.py (the precision gate)

`tests/test_gate.py`:
```python
"""TDD for engine.gate: the precision rules."""
from engine.gate import apply_gate, passes_gate
from engine.schema import Comment


def _c(**kw):
    base = dict(path="a.py", line=10, severity="minor", category="correctness",
                title="t", body="b", confidence=0.8)
    base.update(kw)
    return Comment(**base)


def test_confidence_floor_drops_unsure_findings():
    unsure = _c(confidence=0.65)
    assert passes_gate(unsure, min_confidence=0.7, allow_nits=False) is False
    assert passes_gate(unsure, min_confidence=0.6, allow_nits=False) is True


def test_nits_dropped_unless_allowed_and_confident():
    nit = _c(severity="nit", confidence=0.95)
    assert passes_gate(nit, min_confidence=0.7, allow_nits=False) is False
    assert passes_gate(nit, min_confidence=0.7, allow_nits=True) is True
    unsure_nit = _c(severity="nit", confidence=0.75)
    assert passes_gate(unsure_nit, min_confidence=0.7, allow_nits=True) is False


def test_style_category_needs_high_confidence_even_when_not_nit():
    style = _c(category="style", confidence=0.8)
    assert passes_gate(style, min_confidence=0.7, allow_nits=False) is False
    style_hi = _c(category="style", confidence=0.95)
    assert passes_gate(style_hi, min_confidence=0.7, allow_nits=False) is True


def test_dedupe_keeps_most_confident_on_same_line():
    a = _c(line=100, confidence=0.9, title="first")
    b = _c(line=102, confidence=0.8, title="second")   # within ±3
    c = _c(line=100, confidence=0.7, title="first")    # same title
    out = apply_gate([a, b, c], min_confidence=0.7, allow_nits=False)
    assert out == [a]


def test_apply_gate_filters_then_dedupes():
    keep = _c(severity="blocker", confidence=0.95, line=1, title="real bug")
    drop = _c(confidence=0.5, line=2, title="noise")
    out = apply_gate([keep, drop], min_confidence=0.7, allow_nits=False)
    assert out == [keep]
```

Run (expect FAIL): `.venv/bin/python -m pytest tests/test_gate.py -q` → `E   ModuleNotFoundError: No module named 'engine.gate'`

Create `engine/gate.py`:
```python
"""The precision gate — the only thing between raw model output and what a
human reviewer would tolerate. Two conservative rules:

1. Confidence floor: the model must believe its own finding.
2. Nit suppression: style/formatting noise is dropped unless the model is
   very sure, and only when nits are enabled at all.

Everything downstream (eval, reports) sees only gated comments.
"""
from __future__ import annotations

from collections.abc import Iterable

from .schema import Comment

NIT_CATEGORIES = {"style"}


def passes_gate(comment: Comment, min_confidence: float, allow_nits: bool) -> bool:
    if comment.confidence < min_confidence:
        return False
    if comment.severity == "nit":
        return allow_nits and comment.confidence >= 0.9
    if comment.category in NIT_CATEGORIES and comment.confidence < 0.9:
        return False
    return True


def dedupe(comments: Iterable[Comment]) -> list[Comment]:
    """Same file + line within ±3, or identical title: keep the most confident."""
    kept: list[Comment] = []
    for c in sorted(comments, key=lambda c: -c.confidence):
        clash = any(
            o.path == c.path and abs(o.line - c.line) <= 3 for o in kept
        ) or any(o.title.strip().lower() == c.title.strip().lower() for o in kept)
        if not clash:
            kept.append(c)
    return kept


def apply_gate(comments: Iterable[Comment], min_confidence: float, allow_nits: bool) -> list[Comment]:
    return dedupe([c for c in comments if passes_gate(c, min_confidence, allow_nits)])
```

Run (expect PASS): `.venv/bin/python -m pytest tests/test_gate.py -q` → `5 passed in 0.04s`

```bash
git add -A && git commit -m "feat(engine): precision gate (confidence floor, nit suppression, dedupe)"
```

### Task 4 — engine/prompt.py

`tests/test_prompt.py`:
```python
"""TDD for engine.prompt: structure, truncation, version stamping."""
from engine.prompt import PROMPT_VERSION, build_messages


def test_messages_shape():
    msgs = build_messages("Add feature", "because reasons",
                          [{"path": "a.py", "patch": "+x = 1"}])
    assert [m["role"] for m in msgs] == ["system", "user"]
    assert "precision-first" in msgs[0]["content"]
    assert "json" in msgs[0]["content"].lower()
    user = msgs[1]["content"]
    assert "# PR: Add feature" in user
    assert "because reasons" in user
    assert "### a.py" in user
    assert "+x = 1" in user


def test_empty_patch_and_body_handled():
    msgs = build_messages("t", "", [{"path": "a.py", "patch": ""},
                                    {"path": "b.py", "patch": "+y"}])
    user = msgs[1]["content"]
    assert "### a.py" not in user
    assert "### b.py" in user


def test_long_patch_truncated():
    patch = "\n".join(f"+line {i}" for i in range(900))
    msgs = build_messages("t", "b", [{"path": "big.py", "patch": patch}])
    user = msgs[1]["content"]
    assert "truncated 500 more lines" in user
    assert PROMPT_VERSION == "v1"
```

Run (expect FAIL): `.venv/bin/python -m pytest tests/test_prompt.py -q` → `E   ModuleNotFoundError: No module named 'engine.prompt'`

Create `engine/prompt.py`:
```python
"""Prompt construction. PROMPT_VERSION is part of the LLM cache key, so
bumping it deliberately invalidates cached responses when the prompt changes.
"""
from __future__ import annotations

PROMPT_VERSION = "v1"

SYSTEM = """You are a senior code reviewer with a precision-first mandate. You review
one pull request's diff and report only findings a senior engineer would
insist on fixing before merge.

Rules (breaking these is worse than missing a bug):
- Report a finding ONLY when you can point at the exact changed line and
  explain the concrete failure it causes: data loss, crash, wrong result,
  security hole, broken invariant, silent behavior change.
- If you are not sure, DO NOT comment. Omission is cheap; a wrong or nitpicky
  comment destroys trust and gets the reviewer turned off.
- NEVER report style, formatting, naming, or "consider extracting" unless the
  code is actually incorrect.
- One finding per distinct root cause; do not repeat the same issue per line.
- Quote the offending code in the body. Then one sentence: the failure mode.
  Then one sentence: the fix.
- Rate confidence honestly. 1.0 = "I traced the code and I am certain".
  Below 0.7 = "probably noise, do not post".

Output ONLY a JSON array — no prose, no markdown fences:
[{"path": "...", "line": 123, "severity": "blocker|major|minor|nit",
  "category": "correctness|data-loss|security|concurrency|performance|api-misuse|test|style",
  "title": "short imperative title", "body": "what breaks and why, then the fix",
  "confidence": 0.0-1.0}]

An empty array [] is a valid and often correct answer."""

MAX_PATCH_LINES = 400


def _truncate(patch: str) -> str:
    lines = patch.splitlines()
    if len(lines) <= MAX_PATCH_LINES:
        return patch
    head = lines[:MAX_PATCH_LINES]
    return "\n".join(head) + f"\n... [truncated {len(lines) - MAX_PATCH_LINES} more lines]"


def build_messages(title: str, body: str, files: list[dict]) -> list[dict]:
    """files: [{"path": ..., "patch": ...}] as stored by the ingest step."""
    parts = [f"# PR: {title}"]
    if body:
        parts.append(f"## PR description\n{body}")
    parts.append("## Changed files (unified diffs)")
    for f in files:
        if not f.get("patch"):
            continue
        parts.append(f"### {f['path']}\n```diff\n{_truncate(f['patch'])}\n```")
    return [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": "\n\n".join(parts)},
    ]
```

Run (expect PASS): `.venv/bin/python -m pytest tests/test_prompt.py -q` → `3 passed in 0.04s`

```bash
git add -A && git commit -m "feat(engine): precision-first prompt with version stamping"
```

### Task 5 — engine/client.py

`tests/test_client.py`:
```python
"""TDD for engine.client: caching, and lazy SDK import for tests."""
import sys
import types

import pytest

from engine import client as client_mod
from engine.config import Settings


def _settings():
    return Settings(base_url="https://example.invalid/v1", api_key="k",
                    model="m", min_confidence=0.7, allow_nits=False)


class _FakeCompletions:
    def __init__(self, store):
        self.store = store

    def create(self, **kwargs):
        self.store["calls"] += 1
        return types.SimpleNamespace(
            choices=[types.SimpleNamespace(
                message=types.SimpleNamespace(content="[]"))])


def _install_fake_openai(monkeypatch, store):
    fake_openai = types.ModuleType("openai")

    class _FakeClient:
        def __init__(self, **kwargs):
            self.chat = types.SimpleNamespace(
                completions=_FakeCompletions(store))

    fake_openai.OpenAI = _FakeClient
    monkeypatch.setitem(sys.modules, "openai", fake_openai)


def test_cache_hit_skips_api(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    calls = {"n": 0}
    _install_fake_openai(monkeypatch, calls)

    msgs = [{"role": "user", "content": "hi"}]
    first = client_mod.chat(msgs, _settings(), "v1")
    second = client_mod.chat(msgs, _settings(), "v1")
    assert first == second == "[]"
    assert calls["n"] == 1                      # second call served from cache
    assert (tmp_path / "data/cache").exists()


def test_prompt_version_change_misses_cache(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    calls = {"n": 0}
    _install_fake_openai(monkeypatch, calls)

    msgs = [{"role": "user", "content": "hi"}]
    client_mod.chat(msgs, _settings(), "v1")
    client_mod.chat(msgs, _settings(), "v2")
    assert calls["n"] == 2
```

Run (expect FAIL): `.venv/bin/python -m pytest tests/test_client.py -q` → `E   ModuleNotFoundError: No module named 'engine.client'`

Create `engine/client.py`:
```python
"""LLM call with an on-disk response cache.

Cache key = sha1(model + prompt_version + messages). Iterating on the gate
(min_confidence, allow_nits) or dedupe needs zero new API calls; bumping
PROMPT_VERSION or changing the model invalidates the cache automatically.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .config import Settings

CACHE_DIR = Path("data/cache")


def _cache_key(model: str, prompt_version: str, messages: list[dict]) -> str:
    payload = json.dumps(messages, sort_keys=True)
    return hashlib.sha1(f"{model}::{prompt_version}::{payload}".encode()).hexdigest()


def chat(messages: list[dict], settings: Settings, prompt_version: str) -> str:
    """Return the assistant message content, cached to data/cache/."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file = CACHE_DIR / f"{_cache_key(settings.model, prompt_version, messages)}.json"
    if cache_file.exists():
        return json.loads(cache_file.read_text())["content"]

    from openai import OpenAI  # lazy: unit tests never need the SDK installed

    client = OpenAI(base_url=settings.base_url, api_key=settings.api_key or "missing-key")
    resp = client.chat.completions.create(
        model=settings.model,
        messages=messages,
        temperature=0,
    )
    content = resp.choices[0].message.content or ""
    cache_file.write_text(json.dumps({"content": content}))
    return content
```

Run (expect PASS): `.venv/bin/python -m pytest tests/test_client.py -q` → `2 passed in 0.05s`

```bash
git add -A && git commit -m "feat(engine): cached OpenAI-compatible client"
```

### Task 6 — engine/reviewer.py

`tests/test_reviewer.py`:
```python
"""TDD for engine.reviewer: parse robustness, clamping, gate integration."""
from engine import reviewer
from engine.config import Settings


def _settings(**kw):
    base = dict(base_url="u", api_key="k", model="m", min_confidence=0.7, allow_nits=False)
    base.update(kw)
    return Settings(**base)


def _pr():
    return {"number": 39, "title": "t", "body": "",
            "files": [{"path": "a.py", "patch": "+x"}]}


def test_parse_findings_handles_prose_and_bad_json():
    assert reviewer.parse_findings("no json here") == []
    assert reviewer.parse_findings('```json\n[{"path": "a.py", "line": 1, "confidence": 0.9}]\n```') == [
        {"path": "a.py", "line": 1, "confidence": 0.9}
    ]


def test_to_comment_clamps_and_defaults():
    c = reviewer.to_comment({"path": "a.py", "line": "-5", "confidence": "9",
                             "severity": "CRITICAL", "title": " T ", "body": " b "})
    assert c is not None
    assert (c.line, c.confidence, c.severity, c.title, c.body) == (0, 1.0, "minor", "T", "b")
    assert reviewer.to_comment({"line": 3, "confidence": 0.9}) is None  # no path


def test_review_pr_applies_gate_and_sorts(monkeypatch):
    payload = ('[{"path": "a.py", "line": 10, "severity": "blocker",'
               ' "category": "data-loss", "title": "real", "body": "b", "confidence": 0.95},'
               ' {"path": "a.py", "line": 11, "severity": "nit", "title": "noise",'
               ' "body": "b", "confidence": 0.99}]')
    monkeypatch.setattr(reviewer, "chat", lambda *a, **k: payload)
    out = reviewer.review_pr(_pr(), _settings())
    assert len(out) == 1
    assert out[0].title == "real"
```

Run (expect FAIL): `.venv/bin/python -m pytest tests/test_reviewer.py -q` → `E   ModuleNotFoundError: No module named 'engine.reviewer'`

Create `engine/reviewer.py`:
```python
"""review_pr: prompt -> model -> tolerant parse -> gate -> sorted comments."""
from __future__ import annotations

import json

from .client import chat
from .config import Settings
from .gate import apply_gate
from .prompt import PROMPT_VERSION, build_messages
from .schema import Comment

VALID_SEVERITIES = ("blocker", "major", "minor", "nit")


def parse_findings(text: str) -> list[dict]:
    """Tolerantly extract the JSON array from model output."""
    start, end = text.find("["), text.rfind("]")
    if start == -1 or end <= start:
        return []
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return []
    return [d for d in data if isinstance(d, dict)]


def to_comment(d: dict) -> Comment | None:
    """Map one raw model dict to a Comment, clamping junk values."""
    path = d.get("path")
    if not isinstance(path, str) or not path:
        return None
    try:
        line = int(d.get("line") or 0)
        confidence = float(d.get("confidence") or 0.0)
    except (TypeError, ValueError):
        return None
    severity = d.get("severity") if d.get("severity") in VALID_SEVERITIES else "minor"
    return Comment(
        path=path,
        line=max(line, 0),
        severity=severity,
        category=str(d.get("category") or "correctness"),
        title=str(d.get("title") or "untitled").strip(),
        body=str(d.get("body") or "").strip(),
        confidence=min(max(confidence, 0.0), 1.0),
    )


def review_pr(pr: dict, settings: Settings) -> list[Comment]:
    """pr: one record from data/prs.jsonl (title, body, files)."""
    messages = build_messages(pr.get("title", ""), pr.get("body") or "", pr.get("files", []))
    text = chat(messages, settings, PROMPT_VERSION)
    comments = [c for c in (to_comment(d) for d in parse_findings(text)) if c is not None]
    return sorted(
        apply_gate(comments, settings.min_confidence, settings.allow_nits),
        key=lambda c: c.sort_key(),
    )
```

Run (expect PASS): `.venv/bin/python -m pytest tests/test_reviewer.py -q` → `3 passed in 0.04s`

```bash
git add -A && git commit -m "feat(engine): reviewer with tolerant parse and gate integration"
```

### Task 7 — ingest/pull_requests.py

`tests/test_ingest.py`:
```python
"""TDD for ingest.pull_requests: gh wrapper, cleaning rules, JSONL shape."""
import json

import pytest

from ingest import pull_requests


@pytest.fixture
def fake_gh(monkeypatch):
    calls = []

    def _run(args):
        calls.append(args)
        if args[0] == "pr":
            return json.dumps({
                "number": 39, "title": "T", "body": "B",
                "files": [
                    {"path": "orchestrator/runner.py", "patch": "@@ -1 +1 @@\n+a"},
                    {"path": "static/chart_1.png", "patch": "binary"},
                    {"path": "package-lock.json", "patch": "+{}"},
                    {"path": "big.py", "patch": "\n".join(["+x"] * 500)},
                ],
            })
        return json.dumps([
            {"path": "orchestrator/runner.py", "line": 12, "body": "P2 finding"},
        ])

    monkeypatch.setattr(pull_requests.subprocess, "run",
                        lambda cmd, **kw: type("P", (), {
                            "returncode": 0, "stdout": _run(cmd[1:]), "stderr": ""})())
    return calls


def test_fetch_pr_shape(fake_gh):
    rec = pull_requests.fetch_pr("owner/repo", 39)
    assert rec["number"] == 39 and rec["title"] == "T" and rec["body"] == "B"
    assert rec["line_comments"] == [{"path": "orchestrator/runner.py",
                                     "line": 12, "body": "P2 finding"}]


def test_clean_files_skips_generated_and_truncates():
    files = pull_requests._clean_files([
        {"path": "static/chart_1.png", "patch": "binary"},
        {"path": "package-lock.json", "patch": "+{}"},
        {"path": "big.py", "patch": "\n".join(["+x"] * 500)},
    ])
    assert [f["path"] for f in files] == ["big.py"]
    assert "truncated 100 more lines" in files[0]["patch"]


def test_main_writes_jsonl(tmp_path, fake_gh, capsys):
    out = tmp_path / "prs.jsonl"
    rc = pull_requests.main(["--repo", "owner/repo", "--prs", "39,40",
                             "--out", str(out)])
    assert rc == 0
    lines = out.read_text().splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0])["number"] == 39
    assert "wrote" in capsys.readouterr().out


def test_gh_failure_raises(monkeypatch):
    monkeypatch.setattr(pull_requests.subprocess, "run",
                        lambda cmd, **kw: type("P", (), {
                            "returncode": 1, "stdout": "", "stderr": "boom"})())
    with pytest.raises(RuntimeError, match="boom"):
        pull_requests.fetch_pr("owner/repo", 1)
```

Run (expect FAIL): `.venv/bin/python -m pytest tests/test_ingest.py -q` → `E   ModuleNotFoundError: No module named 'ingest'`

Create `ingest/pull_requests.py`:
```python
"""Fetch PRs (diffs + review data) from GitHub via the `gh` CLI.

Uses the user's existing gh authentication — no tokens in code, no SDK dep.
Writes one JSON record per PR to data/prs.jsonl.

    python -m ingest.pull_requests --repo alexyaoyang/Olympus \
        --prs 39,40,41,44 --out data/prs.jsonl
"""
from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

# Generated/irrelevant paths: not worth review tokens.
SKIP_PREFIXES = ("static/", ".venv/", "__pycache__/", "node_modules/")
SKIP_FILES = {"package-lock.json", "yarn.lock", "poetry.lock"}
MAX_PATCH_LINES = 400


def _run_gh(args: list[str]) -> str:
    proc = subprocess.run(["gh", *args], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout


def fetch_pr_diff(repo: str, number: int) -> str:
    """Raw unified diff of a PR (used for ground-truth hunk lines)."""
    return _run_gh(["pr", "diff", str(number), "--repo", repo])


def _clean_files(files: list[dict]) -> list[dict]:
    out = []
    for f in files:
        path = f.get("path", "")
        if not f.get("patch"):
            continue
        if path in SKIP_FILES or path.startswith(SKIP_PREFIXES):
            continue
        patch = f["patch"]
        lines = patch.splitlines()
        if len(lines) > MAX_PATCH_LINES:
            patch = "\n".join(lines[:MAX_PATCH_LINES]) + \
                f"\n... [truncated {len(lines) - MAX_PATCH_LINES} more lines]"
        out.append({"path": path, "patch": patch})
    return out


def fetch_pr(repo: str, number: int) -> dict:
    meta = json.loads(_run_gh([
        "pr", "view", str(number), "--repo", repo,
        "--json", "number,title,body,files",
    ]))
    line_comments = json.loads(_run_gh([
        "api", f"repos/{repo}/pulls/{number}/comments",
    ]))
    return {
        "number": meta["number"],
        "title": meta["title"],
        "body": meta.get("body") or "",
        "files": _clean_files(meta.get("files") or []),
        "line_comments": [
            {"path": c.get("path", ""), "line": c.get("line") or 0,
             "body": c.get("body") or ""}
            for c in line_comments
        ],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", required=True, help="owner/name, e.g. alexyaoyang/Olympus")
    ap.add_argument("--prs", required=True, help="comma-separated PR numbers, e.g. 39,40,41,44")
    ap.add_argument("--out", default="data/prs.jsonl")
    args = ap.parse_args(argv)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w") as fh:
        for n in (int(x) for x in args.prs.split(",") if x.strip()):
            rec = fetch_pr(args.repo, n)
            fh.write(json.dumps(rec) + "\n")
            print(f"PR {n}: {len(rec['files'])} files, "
                  f"{len(rec['line_comments'])} line comments")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

Run (expect PASS): `.venv/bin/python -m pytest tests/test_ingest.py -q` → `4 passed in 0.06s`

```bash
git add -A && git commit -m "feat(ingest): gh-based PR fetcher writing prs.jsonl"
```

### Task 8 — eval/ground_truth.py

`tests/test_ground_truth.py`:
```python
"""TDD for eval.ground_truth: summary body parsing, hunk parsing, candidates."""
from eval.ground_truth import (attach_candidate_files, inline_comment_issues,
                               parse_summary_body, summary_diff_hunks)

SUMMARY_BODY = """Addresses the reviewer findings from the post-merge `/review`.

## Severity-critical (data loss)

**PR#40 D1 — non-streaming fallback report discarded after a stalled stream.** `_stream_hollow` declared any run with events non-empty hollow, then finalized with only the streamed aggregate.

**PR#39 D1 — migration could overwrite live artifacts.** `migrate_flat_files` resolved duplicate basenames by mtime.

## Medium

**PR#41 D2/D3** — AGENTS.md builder count corrected to four; `sse_heartbeat_ms` becomes real config.
"""


def test_parse_summary_body():
    issues = parse_summary_body(SUMMARY_BODY)
    assert [(i.pr, i.id, i.severity) for i in issues] == [
        (40, "D1", "critical"), (39, "D1", "critical"), (41, "D2/D3", "medium")]
    assert "stalled stream" in issues[0].title
    assert "_stream_hollow" in issues[0].description


def test_summary_diff_hunks():
    diff = ("diff --git a/web/routes/streaming_service.py b/web/routes/streaming_service.py\n"
            "@@ -300,6 +310,9 @@ def f():\n context\n"
            "diff --git a/config.py b/config.py\n"
            "@@ -10 +12 @@\n-x\n")
    hunks = summary_diff_hunks(diff)
    assert hunks["web/routes/streaming_service.py"] == set(range(310, 319))
    assert hunks["config.py"] == {12}


def test_attach_candidate_files_intersects():
    issues = parse_summary_body(SUMMARY_BODY)
    prs = {40: {"files": [{"path": "web/routes/streaming_service.py", "patch": ""},
                          {"path": "other.py", "patch": ""}]},
           39: {"files": [{"path": "static_layout.py", "patch": ""}]}}
    diff = ("diff --git a/web/routes/streaming_service.py b/web/routes/streaming_service.py\n"
            "@@ -1 +1 @@\n+x\n"
            "diff --git a/config.py b/config.py\n"
            "@@ -1 +1 @@\n+x\n")
    attach_candidate_files(issues, diff, prs)
    by_key = {(i.pr, i.id): i.candidate_files for i in issues}
    assert by_key[(40, "D1")] == {"web/routes/streaming_service.py"}
    assert by_key[(39, "D1")] == set()          # static_layout not in summary diff
    assert by_key[(41, "D2/D3")] == set()


def test_inline_comment_issues():
    prs = {39: {"line_comments": [
        {"path": "orchestrator/runner.py", "line": 12,
         "body": "P2 Badge Preserve report archives from stream cleanup"},
        {"path": "orchestrator/runner.py", "line": 20, "body": "Done"}]}}
    issues = inline_comment_issues(prs)
    assert len(issues) == 1                    # "Done" too short to count
    assert issues[0].severity == "inline"
    assert issues[0].candidate_files == {"orchestrator/runner.py"}
```

Run (expect FAIL): `.venv/bin/python -m pytest tests/test_ground_truth.py -q` → `E   ModuleNotFoundError: No module named 'eval'`

Create `eval/ground_truth.py`:
```python
"""Turn a post-merge review summary PR (e.g. #44) into ground-truth issues.

The summary body enumerates findings as bold bullets:

    **PR#40 D1 — non-streaming fallback report discarded after a stalled stream.**
    `_stream_hollow` declared any run with events non-empty hollow, ...

Each bullet becomes one GroundTruthIssue. Because the body does not name file
paths reliably, candidate files are derived structurally: files changed by the
summary PR that were ALSO changed by the originating PR (a fix for a bug
introduced in PR N must touch a file PR N touched).

Inline review comments left on the originating PRs themselves are added as
ground-truth issues too.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

OPENER_RE = re.compile(r"\*\*PR#(\d+)\s+([A-Z]\d+(?:/[A-Z]\d+)*)")
HEADING_RE = re.compile(r"^##\s+(.+)$", re.M)
HUNK_RE = re.compile(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


@dataclass
class GroundTruthIssue:
    pr: int
    id: str            # e.g. "D1" or "D2/D3"
    title: str
    description: str
    severity: str      # "critical" | "medium" | "inline"
    candidate_files: set[str] = field(default_factory=set)


def _clean_title(raw: str) -> str:
    t = raw.strip().lstrip("*").strip().lstrip("—–-").strip()
    return t.rstrip("*").strip()


def parse_summary_body(body: str) -> list[GroundTruthIssue]:
    """Parse the review-summary PR body into issues (severity from section)."""
    issues: list[GroundTruthIssue] = []
    headings = [(m.start(), m.group(1)) for m in HEADING_RE.finditer(body)]
    matches = list(OPENER_RE.finditer(body))
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(body)
        bullet = body[m.end():end]
        first, _, rest = bullet.partition("\n")
        section = next((h for pos, h in reversed(headings) if pos < m.start()), "")
        severity = "critical" if "critical" in section.lower() else "medium"
        issues.append(GroundTruthIssue(
            pr=int(m.group(1)), id=m.group(2),
            title=_clean_title(first), description=rest.strip(),
            severity=severity))
    return issues


def summary_diff_hunks(diff_text: str) -> dict[str, set[int]]:
    """New-side changed line numbers per file, from a unified diff."""
    hunks: dict[str, set[int]] = {}
    path = None
    for line in diff_text.splitlines():
        if line.startswith("diff --git"):
            m = re.search(r"b/(.+)$", line)
            path = m.group(1) if m else None
        elif line.startswith("@@") and path:
            m = HUNK_RE.match(line)
            if m:
                start = int(m.group(1))
                count = int(m.group(2) or 1)
                hunks.setdefault(path, set()).update(range(start, start + count))
    return hunks


def attach_candidate_files(issues: list[GroundTruthIssue],
                           summary_diff: str,
                           prs_by_number: dict[int, dict]) -> None:
    """candidate_files = (files changed by summary PR) ∩ (files changed by
    the originating PR), in place."""
    changed_by_summary = set(summary_diff_hunks(summary_diff))
    for issue in issues:
        origin = prs_by_number.get(issue.pr, {})
        changed_by_pr = {f["path"] for f in origin.get("files", [])}
        issue.candidate_files = changed_by_summary & changed_by_pr


def inline_comment_issues(prs_by_number: dict[int, dict]) -> list[GroundTruthIssue]:
    """Inline review comments on the originating PRs are ground truth too."""
    issues = []
    for number, pr in prs_by_number.items():
        for c in pr.get("line_comments", []):
            if c.get("path") and len(c.get("body", "")) >= 20:
                issues.append(GroundTruthIssue(
                    pr=number, id="inline", title=c["body"][:80],
                    description=c["body"], severity="inline",
                    candidate_files={c["path"]}))
    return issues
```

Run (expect PASS): `.venv/bin/python -m pytest tests/test_ground_truth.py -q` → `4 passed in 0.05s`

```bash
git add -A && git commit -m "feat(eval): ground truth from PR #44 summary body and inline comments"
```

### Task 9 — eval/match.py

`tests/test_match.py`:
```python
"""TDD for eval.match: token overlap and the file+signal match rule."""
from engine.schema import Comment
from eval.ground_truth import GroundTruthIssue
from eval.match import comment_matches_issue, match_all, shared_tokens


def _c(path="web/routes/streaming_service.py", line=310, title="", body="", conf=0.9):
    return Comment(path=path, line=line, severity="major", category="correctness",
                   title=title, body=body, confidence=conf)


def _issue():
    return GroundTruthIssue(pr=40, id="D1",
                            title="non-streaming fallback report discarded after a stalled stream",
                            description="_stream_hollow declared any run with events "
                                        "non-empty hollow then finalized with only "
                                        "the streamed aggregate",
                            severity="critical",
                            candidate_files={"web/routes/streaming_service.py"})


def test_shared_tokens_semantic_pair():
    a = "discard fallback report when the stream stalls"
    b = "non-streaming fallback report discarded after a stalled stream"
    assert len(shared_tokens(a, b)) >= 3


def test_shared_tokens_unrelated_pair():
    a = "consider renaming this variable"
    b = "migration could overwrite live artifacts"
    assert len(shared_tokens(a, b)) < 3


def test_match_by_token_overlap():
    hunk = {"web/routes/streaming_service.py": {310, 311}}
    c = _c(line=999, title="discard fallback report when the stream stalls",
           body="the hollow check drops run_one fallback report")
    assert comment_matches_issue(c, _issue(), hunk) is True


def test_match_by_line_proximity():
    hunk = {"web/routes/streaming_service.py": {310, 311}}
    c = _c(line=340, title="unrelated wording", body="zzz")
    assert comment_matches_issue(c, _issue(), hunk) is True
    c_far = _c(line=500, title="unrelated wording", body="zzz")
    assert comment_matches_issue(c_far, _issue(), hunk) is False


def test_match_requires_candidate_file():
    hunk = {"web/routes/streaming_service.py": {310}}
    c = _c(path="config.py", line=310, title="discard fallback report when the stream stalls",
           body="b")
    assert comment_matches_issue(c, _issue(), hunk) is False


def test_match_all_is_one_to_one():
    hunk = {"web/routes/streaming_service.py": {310}}
    c1 = _c(title="discard fallback report when the stream stalls", conf=0.9)
    c2 = _c(title="stalled stream discards the fallback report", conf=0.8)
    pairs = match_all([c1, c2], [_issue()], hunk)
    assert len(pairs) == 1 and pairs[0][0] is c1
```

Run (expect FAIL): `.venv/bin/python -m pytest tests/test_match.py -q` → `E   ModuleNotFoundError: No module named 'eval.match'`

Create `eval/match.py`:
```python
"""Match engine comments to ground-truth issues.

A comment matches an issue when BOTH hold:
  - the comment's file is one of the issue's candidate files, AND
  - either the two texts share >= MIN_SHARED_TOKENS significant tokens,
    or the comment's line is within LINE_TOLERANCE of a fix hunk in that file.

Significant tokens: lowercased [a-z0-9_]+ of length >= 4, crude singular
strip, minus a small stopword set. Deliberately simple and pinned by tests;
tune only through the tests.
"""
from __future__ import annotations

import re

from engine.schema import Comment
from eval.ground_truth import GroundTruthIssue

LINE_TOLERANCE = 50
MIN_SHARED_TOKENS = 3
STOPWORDS = {"this", "that", "with", "from", "have", "when", "then", "than",
             "into", "over", "only", "also", "some", "each", "which", "would",
             "could", "should", "there", "their", "will", "been", "were",
             "after", "before", "about", "does", "done"}


def significant_tokens(text: str) -> set[str]:
    out = set()
    for tok in re.findall(r"[a-z0-9_]+", text.lower()):
        if len(tok) >= 4 and tok not in STOPWORDS:
            out.add(tok[:-1] if tok.endswith("s") and len(tok) > 4 else tok)
    return out


def shared_tokens(a: str, b: str) -> set[str]:
    return significant_tokens(a) & significant_tokens(b)


def comment_matches_issue(comment: Comment, issue: GroundTruthIssue,
                          hunk_lines: dict[str, set[int]]) -> bool:
    if comment.path not in issue.candidate_files:
        return False
    if len(shared_tokens(comment.title + " " + comment.body,
                         issue.title + " " + issue.description)) >= MIN_SHARED_TOKENS:
        return True
    return any(abs(comment.line - ln) <= LINE_TOLERANCE
               for ln in hunk_lines.get(comment.path, ()))


def match_all(comments: list[Comment], issues: list[GroundTruthIssue],
              hunk_lines: dict[str, set[int]]) -> list[tuple[Comment, GroundTruthIssue]]:
    """Greedy 1:1 matching, most confident comments first."""
    pairs: list[tuple[Comment, GroundTruthIssue]] = []
    taken: set[int] = set()
    for c in sorted(comments, key=lambda c: -c.confidence):
        for i, issue in enumerate(issues):
            if i in taken:
                continue
            if comment_matches_issue(c, issue, hunk_lines):
                pairs.append((c, issue))
                taken.add(i)
                break
    return pairs
```

Run (expect PASS): `.venv/bin/python -m pytest tests/test_match.py -q` → `6 passed in 0.05s`

```bash
git add -A && git commit -m "feat(eval): comment-to-issue matching with token and line signals"
```

### Task 10 — eval/metrics.py

`tests/test_metrics.py`:
```python
"""TDD for eval.metrics: pure arithmetic on synthetic data."""
from engine.schema import Comment
from eval.ground_truth import GroundTruthIssue
from eval.metrics import bar_report, evaluate


def _c(sev="major", conf=0.9):
    return Comment(path="a.py", line=1, severity=sev, category="correctness",
                   title="t", body="b", confidence=conf)


def _issue(pr=39, sev="medium", iid="D1"):
    return GroundTruthIssue(pr=pr, id=iid, title="t", description="d",
                            severity=sev, candidate_files={"a.py"})


def test_per_pr_precision_and_recall():
    issues = [_issue(sev="critical"), _issue(iid="D2")]
    comments = {39: [_c()]}
    per_pr, agg = evaluate(comments, issues, {"a.py": {1}}, [39])
    m = per_pr[0]
    assert m.engine_comments == 1 and m.matched == 1
    assert m.precision == 1.0
    assert m.recall == 0.5          # 1 of 2 issues matched
    assert m.matched_critical == 1 and m.gt_critical == 1
    assert agg.recall == 0.5 and agg.precision == 1.0


def test_zero_comments_zero_division_guards():
    per_pr, agg = evaluate({}, [_issue()], {}, [39])
    assert per_pr[0].precision is None
    assert agg.precision == 0.0 and agg.recall == 0.0 and agg.nit_rate == 0.0


def test_nit_rate_counts_nits():
    comments = {39: [_c(sev="nit"), _c(sev="major")]}
    per_pr, agg = evaluate(comments, [], {}, [39])
    assert agg.nits == 1 and agg.nit_rate == 0.5


def test_median_and_bar():
    comments = {39: [_c()], 40: [_c(), _c(), _c(), _c(), _c()]}
    per_pr, agg = evaluate(comments, [], {}, [39, 40])
    assert agg.median_comments_per_pr == 3.0
    rows = dict((r[0], r) for r in bar_report(agg))
    assert rows["median comments/PR"][3] is True    # 3.0 <= 4.0
    assert rows["critical recall"][3] is False      # 0/0 issues -> 0.0 < 1.0
```

Run (expect FAIL): `.venv/bin/python -m pytest tests/test_metrics.py -q` → `E   ModuleNotFoundError: No module named 'eval.metrics'`

Create `eval/metrics.py`:
```python
"""Precision/recall metrics on the spx-forecaster benchmark.

All inputs are pure data; nothing here calls the network or the model.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass

from engine.schema import Comment
from eval.ground_truth import GroundTruthIssue
from eval.match import match_all


@dataclass
class PrMetrics:
    pr: int
    engine_comments: int
    matched: int
    nits: int
    gt_issues: int
    matched_gt: int
    gt_critical: int
    matched_critical: int

    @property
    def precision(self) -> float | None:
        return self.matched / self.engine_comments if self.engine_comments else None

    @property
    def recall(self) -> float | None:
        return self.matched_gt / self.gt_issues if self.gt_issues else None


@dataclass
class Aggregate:
    prs: int
    median_comments_per_pr: float
    engine_comments: int
    matched: int
    nits: int
    gt_issues: int
    matched_gt: int
    gt_critical: int
    matched_critical: int

    @property
    def precision(self) -> float:
        return self.matched / self.engine_comments if self.engine_comments else 0.0

    @property
    def recall(self) -> float:
        return self.matched_gt / self.gt_issues if self.gt_issues else 0.0

    @property
    def nit_rate(self) -> float:
        return self.nits / self.engine_comments if self.engine_comments else 0.0


def evaluate(comments_by_pr: dict[int, list[Comment]],
             issues: list[GroundTruthIssue],
             hunk_lines: dict[str, set[int]],
             benchmark_prs: list[int]) -> tuple[list[PrMetrics], Aggregate]:
    per_pr: list[PrMetrics] = []
    for pr in benchmark_prs:
        comments = comments_by_pr.get(pr, [])
        pr_issues = [i for i in issues if i.pr == pr]
        pairs = match_all(comments, pr_issues, hunk_lines)
        matched_gt_ids = {(i.pr, i.id) for _, i in pairs}
        per_pr.append(PrMetrics(
            pr=pr,
            engine_comments=len(comments),
            matched=len(pairs),
            nits=sum(1 for c in comments if c.severity == "nit"),
            gt_issues=len(pr_issues),
            matched_gt=len(matched_gt_ids),
            gt_critical=sum(1 for i in pr_issues if i.severity == "critical"),
            matched_critical=sum(1 for i in pr_issues
                                 if i.severity == "critical" and (i.pr, i.id) in matched_gt_ids),
        ))
    agg = Aggregate(
        prs=len(per_pr),
        median_comments_per_pr=(statistics.median([m.engine_comments for m in per_pr])
                                if per_pr else 0.0),
        engine_comments=sum(m.engine_comments for m in per_pr),
        matched=sum(m.matched for m in per_pr),
        nits=sum(m.nits for m in per_pr),
        gt_issues=sum(m.gt_issues for m in per_pr),
        matched_gt=sum(m.matched_gt for m in per_pr),
        gt_critical=sum(m.gt_critical for m in per_pr),
        matched_critical=sum(m.matched_critical for m in per_pr),
    )
    return per_pr, agg


BAR = {
    "critical_recall": 1.0,     # 4/4 severity-critical findings flagged
    "precision": 0.80,
    "recall": 0.60,
    "median_comments_per_pr": 4.0,
    "nit_rate": 0.10,
}


def bar_report(agg: Aggregate) -> list[tuple[str, str, str, bool]]:
    """(criterion, actual, required, pass) rows for the stop condition."""
    crit = agg.matched_critical / agg.gt_critical if agg.gt_critical else 0.0
    return [
        ("critical recall", f"{agg.matched_critical}/{agg.gt_critical}",
         f"{BAR['critical_recall']:.0%}", crit >= BAR["critical_recall"]),
        ("precision proxy", f"{agg.precision:.2f}", f">= {BAR['precision']:.2f}",
         agg.precision >= BAR["precision"]),
        ("recall", f"{agg.recall:.2f}", f">= {BAR['recall']:.2f}",
         agg.recall >= BAR["recall"]),
        ("median comments/PR", f"{agg.median_comments_per_pr:.1f}",
         f"<= {BAR['median_comments_per_pr']:.1f}",
         agg.median_comments_per_pr <= BAR["median_comments_per_pr"]),
        ("nit rate", f"{agg.nit_rate:.2f}", f"<= {BAR['nit_rate']:.2f}",
         agg.nit_rate <= BAR["nit_rate"]),
    ]
```

Run (expect PASS): `.venv/bin/python -m pytest tests/test_metrics.py -q` → `4 passed in 0.04s`

```bash
git add -A && git commit -m "feat(eval): precision/recall metrics and the bar"
```

### Task 11 — eval/run.py

`tests/test_eval_run.py`:
```python
"""TDD for eval.run: end-to-end with a stubbed model and fixture data."""
import json

import pytest

from eval import run as run_mod


def _write_prs(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "prs.jsonl").write_text("\n".join(json.dumps(r) for r in [
        {"number": 39, "title": "t", "body": "",
         "files": [{"path": "static_layout.py", "patch": ""}],
         "line_comments": []},
        {"number": 44, "title": "summary", "body": (
            "## Severity-critical (data loss)\n\n"
            "**PR#39 D1 — migration could overwrite live artifacts.** "
            "`migrate_flat_files` resolved duplicate basenames by mtime.\n"),
         "files": [], "line_comments": []},
    ]) + "\n")


def test_run_writes_report_and_log(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    _write_prs(tmp_path)
    payload = json.dumps([{
        "path": "static_layout.py", "line": 10, "severity": "blocker",
        "category": "data-loss", "title": "migration could overwrite live artifacts",
        "body": "migrate_flat_files resolves duplicate basenames by mtime",
        "confidence": 0.95}])

    import engine.reviewer as reviewer
    monkeypatch.setattr(reviewer, "chat", lambda *a, **k: payload)
    import ingest.pull_requests as ing
    monkeypatch.setattr(ing, "_run_gh", lambda args: (
        "diff --git a/static_layout.py b/static_layout.py\n@@ -1 +1 @@\n+x\n"))

    rc = run_mod.main(["--benchmark-prs", "39", "--summary-pr", "44",
                       "--change", "test fixture"])
    assert rc == 0
    reports = list((tmp_path / "reports").glob("eval-*.md"))
    assert len(reports) == 1
    assert "migration could overwrite live artifacts" in reports[0].read_text()
    log = (tmp_path / "reports" / "iteration-log.md").read_text()
    assert "| test fixture |" in log
    out = capsys.readouterr().out
    assert "PASS" in out and "critical recall: 1/1" in out


def test_missing_data_file_aborts(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit, match="ingest"):
        run_mod.main(["--benchmark-prs", "39", "--summary-pr", "44"])
```

Run (expect FAIL): `.venv/bin/python -m pytest tests/test_eval_run.py -q` → `E   ModuleNotFoundError: No module named 'eval.run'`

Create `eval/run.py`:
```python
"""End-to-end benchmark run.

    unset PYTHONPATH
    .venv/bin/python -m eval.run \
        --repo alexyaoyang/Olympus \
        --benchmark-prs 39,40,41 --summary-pr 44 \
        --change "baseline"

Reads data/prs.jsonl (aborts with a hint if missing), reviews each benchmark
PR, scores against the ground truth (summary PR body + inline comments),
writes reports/eval-<ts>-<model>.md, and appends one row to
reports/iteration-log.md. Prints the table and the pass/fail bar.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path

from engine.config import Settings
from engine.reviewer import review_pr
from eval.ground_truth import (attach_candidate_files, inline_comment_issues,
                               parse_summary_body, summary_diff_hunks)
from eval.metrics import Aggregate, bar_report, evaluate
from ingest.pull_requests import fetch_pr_diff

DATA = Path("data/prs.jsonl")
REPORTS = Path("reports")
LOG = REPORTS / "iteration-log.md"
LOG_HEADER = ("| timestamp | change | model | min-conf | precision | recall | "
              "comments/PR (median) | critical | nit rate |\n"
              "|---|---|---|---|---|---|---|---|---|\n")


def load_prs(path: Path) -> dict[int, dict]:
    return {rec["number"]: rec for rec in
            (json.loads(line) for line in path.read_text().splitlines() if line.strip())}


def run(args) -> int:
    REPORTS.mkdir(exist_ok=True)
    if not DATA.exists():
        raise SystemExit(f"{DATA} missing — run ingest.pull_requests first")
    prs = load_prs(DATA)
    summary = prs[args.summary_pr]
    summary_diff = fetch_pr_diff(args.repo, args.summary_pr)
    hunk_lines = summary_diff_hunks(summary_diff)

    issues = parse_summary_body(summary["body"])
    attach_candidate_files(issues, summary_diff, prs)
    issues += inline_comment_issues(prs)

    settings = Settings.from_env(model=args.model,
                                 min_confidence=args.min_confidence,
                                 allow_nits=args.allow_nits)
    comments_by_pr = {n: review_pr(prs[n], settings) for n in args.benchmark_prs}
    per_pr, agg = evaluate(comments_by_pr, issues, hunk_lines, args.benchmark_prs)

    ts = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")
    model_slug = args.model.replace("/", "-").replace(":", "-")
    report = REPORTS / f"eval-{ts}-{model_slug}.md"
    report.write_text(render_report(report.name, args, per_pr, agg, comments_by_pr))
    append_log(ts, args, agg)

    print_table(per_pr, agg)
    print_bar(agg)
    print(f"report: {report}")
    return 0


def render_report(name, args, per_pr, agg, comments_by_pr) -> str:
    lines = [
        f"# Eval: {name}",
        "",
        f"- model: `{args.model}`",
        f"- min_confidence: {args.min_confidence}, allow_nits: {args.allow_nits}",
        f"- benchmark PRs: {args.benchmark_prs}, ground truth: "
        f"PR #{args.summary_pr} body + inline comments",
        "",
        "| PR | engine comments | matched | precision | nits | gt issues | matched gt | recall |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for m in per_pr:
        p = f"{m.precision:.2f}" if m.precision is not None else "n/a"
        r = f"{m.recall:.2f}" if m.recall is not None else "n/a"
        lines.append(f"| {m.pr} | {m.engine_comments} | {m.matched} | {p} | "
                     f"{m.nits} | {m.gt_issues} | {m.matched_gt} | {r} |")
    lines += [
        "",
        f"aggregate: precision={agg.precision:.2f} recall={agg.recall:.2f} "
        f"median_comments_per_pr={agg.median_comments_per_pr:.1f} "
        f"critical={agg.matched_critical}/{agg.gt_critical} nit_rate={agg.nit_rate:.2f}",
        "",
        "## Bar",
        "",
    ]
    for name_, actual, required, ok in bar_report(agg):
        lines.append(f"- [{'x' if ok else ' '}] {name_}: {actual} (required {required})")
    lines += ["", "## Engine comments", ""]
    for pr, comments in comments_by_pr.items():
        lines.append(f"### PR {pr}")
        for c in comments:
            lines.append(f"- `{c.path}:{c.line}` [{c.severity}/{c.category}, "
                         f"conf {c.confidence:.2f}] {c.title} — {c.body}")
        lines.append("")
    return "\n".join(lines)


def append_log(ts: str, args, agg: Aggregate) -> None:
    if not LOG.exists():
        LOG.write_text(LOG_HEADER)
    change = getattr(args, "change", "run")
    LOG.open("a").write(
        f"| {ts} | {change} | {args.model} | {args.min_confidence} | "
        f"{agg.precision:.2f} | {agg.recall:.2f} | {agg.median_comments_per_pr:.1f} | "
        f"{agg.matched_critical}/{agg.gt_critical} | {agg.nit_rate:.2f} |\n")


def print_table(per_pr, agg) -> None:
    print(f"{'PR':>4} {'engine':>6} {'matched':>7} {'prec':>5} {'nits':>4} "
          f"{'gt':>3} {'m-gt':>4} {'recall':>6}")
    for m in per_pr:
        p = f"{m.precision:.2f}" if m.precision is not None else "n/a"
        r = f"{m.recall:.2f}" if m.recall is not None else "n/a"
        print(f"{m.pr:>4} {m.engine_comments:>6} {m.matched:>7} {p:>5} {m.nits:>4} "
              f"{m.gt_issues:>3} {m.matched_gt:>4} {r:>6}")
    print(f"AGG  precision={agg.precision:.2f} recall={agg.recall:.2f} "
          f"median={agg.median_comments_per_pr:.1f}/PR "
          f"critical={agg.matched_critical}/{agg.gt_critical} "
          f"nit_rate={agg.nit_rate:.2f}")


def print_bar(agg) -> None:
    print("bar:")
    for name, actual, required, ok in bar_report(agg):
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}: {actual} (required {required})")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", default="alexyaoyang/Olympus")
    ap.add_argument("--benchmark-prs", default="39,40,41",
                    help="comma-separated PR numbers to review")
    ap.add_argument("--summary-pr", type=int, default=44,
                    help="PR whose body enumerates the ground-truth findings")
    ap.add_argument("--model", default=None, help="override REVIEW_MODEL")
    ap.add_argument("--min-confidence", type=float, default=None)
    ap.add_argument("--allow-nits", action="store_true")
    ap.add_argument("--change", default="run",
                    help="one-line description for the iteration log")
    args = ap.parse_args(argv)
    args.benchmark_prs = [int(x) for x in args.benchmark_prs.split(",") if x.strip()]
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
```

Run (expect PASS): `.venv/bin/python -m pytest tests/test_eval_run.py -q` → `2 passed in 0.09s`

Full suite gate — run (expect PASS):
```bash
unset PYTHONPATH && .venv/bin/python -m pytest -q
```
Expected: `38 passed in 0.6s`

```bash
git add -A && git commit -m "feat(eval): end-to-end benchmark runner with report and iteration log"
```

### Task 12 — Ingest real data + baseline run

```bash
cd ~/Downloads/Projects/Review-Agent
unset PYTHONPATH
cp .env.example .env
```
Edit `.env` and paste your OpenRouter key as `REVIEW_API_KEY` (copy the value from `~/Downloads/Projects/spx-forecaster/.env` — do not print it anywhere).

```bash
unset PYTHONPATH
.venv/bin/python -m ingest.pull_requests --repo alexyaoyang/Olympus --prs 39,40,41,44
wc -l data/prs.jsonl
```
Expected output: four `PR <n>: <files> files, <comments> line comments` lines (file counts vary as `static/` and lockfiles are skipped) followed by `wrote data/prs.jsonl`; then `wc -l` prints `4 data/prs.jsonl`. PR 39 must show `2 line comments`.

```bash
unset PYTHONPATH
.venv/bin/python -m eval.run --repo alexyaoyang/Olympus \
    --benchmark-prs 39,40,41 --summary-pr 44 \
    --change "baseline: prompt v1, z-ai/glm-5.3-flash, conf 0.7"
wc -l reports/iteration-log.md
```
Expected: a per-PR table, an `AGG ...` line, a `bar:` block with PASS/FAIL per criterion, and `report: reports/eval-<ts>-z-ai-glm-5.3-flash.md`. Numbers depend on the model — that is the baseline. Verify: `wc -l reports/iteration-log.md` prints `3` (2 header lines + 1 row). Cost: ~3 calls of 10–20K tokens on the cheap model (a few cents); re-runs with the same model+prompt are served from `data/cache/` for free.

```bash
git add reports/ && git commit -m "docs: baseline eval run"
```

### Task 13 — Iterate to the bar

The `/goal` loop. Each iteration = one change, one logged run. Threshold sweeps are free (cached responses, only the gate re-runs); prompt/model changes re-invoke the API (a few cents each).

```bash
# 1. Threshold sweep — pick the precision/recall knee
unset PYTHONPATH
.venv/bin/python -m eval.run --min-confidence 0.6 --change "sweep: min-confidence 0.6"
.venv/bin/python -m eval.run --min-confidence 0.8 --change "sweep: min-confidence 0.8"
```
Compare the three rows now in `reports/iteration-log.md`; keep the threshold with the best precision at recall >= 0.60.

```bash
# 2. Prompt iteration — only if precision < 0.80 or critical recall < 4/4.
# Edit engine/prompt.py: add ONE rule per version, e.g.
#   v2: "For each finding, name the exact failing input or state change that
#        triggers it. If you cannot, do not report it."
#   v3: "Before reporting, check whether the same root cause is already
#        covered by another finding; report the root, not the symptom."
```
Then bump `PROMPT_VERSION = "v2"` in `engine/prompt.py`, update the assert in `tests/test_prompt.py` (`assert PROMPT_VERSION == "v2"`), run `unset PYTHONPATH && .venv/bin/python -m pytest tests/test_prompt.py -q` (expect `3 passed`), and:
```bash
git add -A && git commit -m "feat(engine): prompt v2 — require concrete failure mode"
unset PYTHONPATH
.venv/bin/python -m eval.run --change "prompt v2: require concrete failure mode"
```

```bash
# 3. Model swap — cache is per-model, so this is 3 fresh calls
unset PYTHONPATH
.venv/bin/python -m eval.run --model deepseek/deepseek-v4.1-flash \
    --change "model: deepseek-v4.1-flash"
```

**Stop condition:** the spike is done when one single run passes ALL five bar criteria simultaneously — critical recall 4/4, precision proxy >= 0.80, recall >= 0.60, median comments/PR <= 4, nit rate <= 0.10. Log every iteration via `--change`. Cap at 10 logged iterations; if the bar is not met, record the best config and stop — the next lever is whole-repo context (see Risks), not endless prompt tuning.

### Task 14 — Wrap up

Update `README.md` with a Results section: winning config (model, `PROMPT_VERSION`, `--min-confidence`), the final bar table, and the final report filename.

```bash
git add -A && git commit -m "docs: record benchmark results"
git tag v0.1
unset PYTHONPATH && .venv/bin/python -m pytest -q
```
Expected final line: `38 passed`.

## Tests / validation

- Per-task TDD is embedded above: each module lands with its test file, a verified failing run first, then a verified passing run, then a commit.
- Full gate at any point: `unset PYTHONPATH && .venv/bin/python -m pytest -q` → `38 passed`.
- The benchmark itself: PRs #39/#40/#41 reviewed by the engine; ground truth = 12 findings enumerated in PR #44's body (4 severity-critical: PR#40 D1/D2, PR#39 D1, PR#41 D1) + 1 inline comment on PR #39. A "match" requires the comment's file to be a candidate file (changed by both the summary PR and the originating PR) AND either >= 3 shared significant tokens with the finding text or the comment's line within ±50 of a fix hunk.
- The bar (all five must pass in one run): critical recall 4/4, precision proxy >= 0.80, recall >= 0.60, median comments/PR <= 4, nit rate <= 0.10.
- What "beat Macroscope" means operationally: Macroscope's public claims (≈2.55 comments/PR, 75% fewer comments than the second-best tool, 48% detection / 98% precision on their private 118-bug benchmark) are self-reported on a different benchmark — not directly comparable. This spike therefore defines its own verifiable bar on a real repo's post-merge-reviewed PRs: few comments per PR (<= 4 median, vs their claimed 2.55), precision proxy >= 0.80, and — the number that actually matters — all four data-loss-class findings caught. Meeting the bar is evidence of precision-first behavior, not a literal benchmark victory; the plan says so in the final report.

## Risks, tradeoffs, and open questions

- **Ground truth is thin and proxy-based.** 12 findings + 1 inline comment across 3 PRs; past PRs carry almost no inline review comments. Matching is heuristic (shared tokens or line proximity within candidate files). Precision proxy counts any unmatched comment as noise, so it may undercount correct-but-undocumented findings; recall only covers documented findings. Treat all numbers as directional, not absolute.
- **"Beat Macroscope" is directional, not literal** (see above). Different benchmark, self-reported competitor numbers.
- **Diff-only context may miss cross-file semantic bugs.** The D1/D2 critical findings required reading code beyond the diff. If critical recall stalls below 4/4 after the prompt iterations, the honest v2 lever is whole-repo context (index changed files + their imports) — explicitly out of spike scope; do not tune prompts forever.
- **Model quality dominates; the gate can only suppress, not create.** If even a frontier model misses the criticals, that is a finding to document, not a bug to fix.
- **Cost control.** Full eval ≈ 3 PRs × ~10–20K tokens ≈ a few cents on the cheap model; the disk cache makes sweeps and gate changes free; each prompt-version bump or model swap re-incurs the small cost.
- **Line-number drift.** Engine comments anchor to PR-diff line numbers; ground-truth hunk lines come from PR #44's diff applied on top of #39–41 — hence the ±50 tolerance. Wider follow-up gaps degrade this heuristic.
- **gh auth and repo identity.** All commands assume `gh` stays authenticated as `alexyaoyang` and the remote is `alexyaoyang/Olympus` (the local folder is named spx-forecaster).
- **Open question — growing the benchmark.** Every future post-merge `/review` the user runs can append a new summary-PR row using the same parser, making the benchmark self-reinforcing. That is the natural v2 of the eval harness, not part of this spike.
