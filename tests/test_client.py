"""TDD for engine.client: caching, and lazy SDK import for tests."""
import sys
import types

import pytest

from engine import client as client_mod
from engine.config import Settings


def _settings(reasoning=None):
    return Settings(base_url="https://example.invalid/v1", api_key="k",
                    model="m", min_confidence=0.7, allow_nits=False,
                    reasoning=reasoning)


class _FakeCompletions:
    def __init__(self, store):
        self.store = store

    def create(self, **kwargs):
        self.store.update(kwargs)          # capture timeout etc. for assertions
        self.store["n"] = self.store.get("n", 0) + 1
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


def test_reasoning_level_change_misses_cache(tmp_path, monkeypatch):
    """reasoning effort changes the API call, so it must be in the cache key."""
    monkeypatch.chdir(tmp_path)
    calls = {"n": 0}
    _install_fake_openai(monkeypatch, calls)

    msgs = [{"role": "user", "content": "hi"}]
    client_mod.chat(msgs, _settings(reasoning="low"), "v1")
    client_mod.chat(msgs, _settings(reasoning="medium"), "v1")
    assert calls["n"] == 2                      # not served from the low cache


def test_request_timeout_is_passed(tmp_path, monkeypatch):
    """A provider-side queue wedge must surface as a retryable failure, not
    an unbounded socket read that silently freezes the whole run."""
    monkeypatch.chdir(tmp_path)
    seen = {}
    _install_fake_openai(monkeypatch, seen)

    msgs = [{"role": "user", "content": "hi"}]
    settings = _settings()
    client_mod.chat(msgs, settings, "v1")

    assert "timeout" in seen, "create() was called without a timeout kwarg"
    assert seen["timeout"] == settings.timeout_s
    assert seen["timeout"] > 0


def test_timeout_default_covers_measured_worst_case(tmp_path, monkeypatch):
    """The default must exceed the measured 576.7s worst-case completion
    (medium effort, 14.2K-token prompt) — a shorter default converts every
    long request into timeout-retry churn."""
    monkeypatch.chdir(tmp_path)
    assert _settings().timeout_s >= 1000


def test_timeout_env_override(monkeypatch):
    """Higher effort levels need longer timeouts; the run must be able to
    raise it without a code change."""
    monkeypatch.setenv("REVIEW_TIMEOUT_S", "2400")
    assert Settings.from_env().timeout_s == 2400.0
    monkeypatch.delenv("REVIEW_TIMEOUT_S")
    assert Settings.from_env().timeout_s == 1200.0
