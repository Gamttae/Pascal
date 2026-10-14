"""TDD for engine.client: caching, lazy SDK import, and route fallthrough."""
import sys
import types

import pytest

from engine import client as client_mod
from engine.config import Route, Settings


def _settings(reasoning=None, routes=None):
    if routes is None:
        routes = (Route(provider="t", base_url="https://example.invalid/v1",
                        api_key="k", model="m"),)
    return Settings(base_url=routes[0].base_url, api_key=routes[0].api_key,
                    model=routes[0].model, min_confidence=0.7, allow_nits=False,
                    reasoning=reasoning, routes=routes)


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


def test_timeout_env_override(tmp_path, monkeypatch):
    """Higher effort levels need longer timeouts; the run must be able to
    raise it without a code change."""
    monkeypatch.chdir(tmp_path)  # isolate from the project .env
    for var in ("REVIEW_MODEL", "REVIEW_BASE_URL", "REVIEW_API_KEY",
                "NOUS_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("NVIDIA_API_KEY", "nv")
    monkeypatch.setenv("REVIEW_TIMEOUT_S", "2400")
    assert Settings.from_env().timeout_s == 2400.0
    monkeypatch.delenv("REVIEW_TIMEOUT_S")
    assert Settings.from_env().timeout_s == 1200.0


class _FailingCompletions:
    """Raises for the first `fail_n` create() calls, then succeeds."""

    def __init__(self, store, fail_n):
        self.store = store
        self.fail_n = fail_n

    def create(self, **kwargs):
        self.store["n"] = self.store.get("n", 0) + 1
        if self.store["n"] <= self.fail_n:
            raise RuntimeError(f"boom {self.store['n']}")
        return types.SimpleNamespace(
            choices=[types.SimpleNamespace(
                message=types.SimpleNamespace(content="[]"))])


def _install_failing_openai(monkeypatch, store, fail_n):
    fake_openai = types.ModuleType("openai")

    class _FakeClient:
        def __init__(self, **kwargs):
            self.chat = types.SimpleNamespace(
                completions=_FailingCompletions(store, fail_n))

    fake_openai.OpenAI = _FakeClient
    monkeypatch.setitem(sys.modules, "openai", fake_openai)


def test_route_failure_falls_through_to_next_route(tmp_path, monkeypatch):
    """A dead primary must not kill the run: the next route answers and the
    answer is cached under ITS model, never the dead primary's."""
    monkeypatch.chdir(tmp_path)
    calls = {"n": 0}
    routes = (
        Route(provider="dead", base_url="https://dead.invalid/v1",
              api_key="k1", model="dead-model"),
        Route(provider="live", base_url="https://live.invalid/v1",
              api_key="k2", model="live-model"),
    )
    # fail_n=6 exhausts the dead route's MAX_ATTEMPTS; call 7 hits the live route
    _install_failing_openai(monkeypatch, calls, fail_n=6)
    msgs = [{"role": "user", "content": "hi"}]
    out = client_mod.chat(msgs, _settings(routes=routes), "v1")
    assert out == "[]"
    assert calls["n"] == 7                       # 6 failures + 1 success
    # cached under the live model, not the dead one
    import hashlib, json
    live_key = hashlib.sha1(
        ("live-model::v1::None::" + json.dumps(msgs, sort_keys=True)).encode()).hexdigest()
    assert (tmp_path / "data" / "cache" / f"{live_key}.json").exists()


def test_all_routes_failing_raises(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    calls = {"n": 0}
    routes = (
        Route(provider="dead", base_url="https://dead.invalid/v1",
              api_key="k1", model="dead-model"),
        Route(provider="dead2", base_url="https://dead2.invalid/v1",
              api_key="k2", model="dead2-model"),
    )
    _install_failing_openai(monkeypatch, calls, fail_n=10**9)
    with pytest.raises(RuntimeError, match="boom"):
        client_mod.chat([{"role": "user", "content": "hi"}],
                        _settings(routes=routes), "v1")
    assert calls["n"] == 12                      # both routes fully retried


def test_cached_route_skips_api_without_falling_through(tmp_path, monkeypatch):
    """A cache hit on the primary must return immediately — no next-route call."""
    monkeypatch.chdir(tmp_path)
    calls = {"n": 0}
    _install_fake_openai(monkeypatch, calls)
    msgs = [{"role": "user", "content": "hi"}]
    routes = (
        Route(provider="a", base_url="https://a.invalid/v1", api_key="k", model="m"),
        Route(provider="b", base_url="https://b.invalid/v1", api_key="k", model="m2"),
    )
    client_mod.chat(msgs, _settings(routes=routes), "v1")
    n_after_first = calls["n"]
    client_mod.chat(msgs, _settings(routes=routes), "v1")
    assert calls["n"] == n_after_first            # second call served from cache


# ── cheapest-provider pin (engine/providers.py) ───────────────────────

def _or_route():
    return (Route(provider="openrouter", base_url="https://openrouter.ai/api/v1",
                  api_key="k", model="m"),)


def test_pin_travels_in_extra_body_not_top_level(tmp_path, monkeypatch):
    """The provider block must ride in extra_body, never as a top-level
    kwarg: the OpenAI SDK rejects unknown top-level arguments before the
    request reaches OpenRouter (the sibling-repo bug this guards)."""
    monkeypatch.chdir(tmp_path)
    seen = {}
    _install_fake_openai(monkeypatch, seen)
    monkeypatch.setattr(
        client_mod.providers, "provider_pin",
        lambda *a, **kw: {"provider": {"only": ["Cheap"], "allow_fallbacks": False}})

    client_mod.chat([{"role": "user", "content": "hi"}], _settings(routes=_or_route()), "v1")

    assert "provider" not in seen, "provider leaked as a top-level kwarg"
    assert seen["extra_body"]["provider"] == {"only": ["Cheap"], "allow_fallbacks": False}


def test_pin_merges_with_reasoning(tmp_path, monkeypatch):
    """Both blocks share extra_body; neither clobbers the other."""
    monkeypatch.chdir(tmp_path)
    seen = {}
    _install_fake_openai(monkeypatch, seen)
    monkeypatch.setattr(
        client_mod.providers, "provider_pin",
        lambda *a, **kw: {"provider": {"only": ["Cheap"], "allow_fallbacks": False}})

    client_mod.chat([{"role": "user", "content": "hi"}],
                    _settings(reasoning="medium", routes=_or_route()), "v1")

    assert seen["extra_body"] == {
        "reasoning": {"effort": "medium"},
        "provider": {"only": ["Cheap"], "allow_fallbacks": False},
    }


def test_pin_absent_leaves_no_extra_body(tmp_path, monkeypatch):
    """No reasoning and no pin → create() called without extra_body."""
    monkeypatch.chdir(tmp_path)
    seen = {}
    _install_fake_openai(monkeypatch, seen)
    monkeypatch.setattr(client_mod.providers, "provider_pin", lambda *a, **kw: None)

    client_mod.chat([{"role": "user", "content": "hi"}], _settings(routes=_or_route()), "v1")

    assert "extra_body" not in seen


def test_non_openrouter_route_never_queries_catalog(tmp_path, monkeypatch):
    """Only OpenRouter routes pin; other providers have no catalog."""
    monkeypatch.chdir(tmp_path)
    calls = {"n": 0}
    _install_fake_openai(monkeypatch, calls)

    def fail(*a, **kw):
        raise AssertionError("catalog queried for a non-OpenRouter route")
    monkeypatch.setattr(client_mod.providers, "provider_pin", fail)

    routes = (Route(provider="nvidia", base_url="https://integrate.api.nvidia.com/v1",
                    api_key="k", model="m"),)
    client_mod.chat([{"role": "user", "content": "hi"}], _settings(routes=routes), "v1")
    assert calls["n"] == 1
