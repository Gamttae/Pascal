"""TDD for engine.config: .env loading, the Hermes-conformant route chain, and
explicit-arg override."""
import os

import pytest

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


def _clear_route_env(monkeypatch):
    for var in ("REVIEW_BASE_URL", "REVIEW_API_KEY", "REVIEW_MODEL",
                "REVIEW_MIN_CONFIDENCE", "REVIEW_ALLOW_NITS",
                "NOUS_API_KEY", "NVIDIA_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(var, raising=False)


def test_default_chain_is_the_keyed_hermes_routes_in_order(tmp_path, monkeypatch):
    """No pin: every keyed Hermes route, config order, first is primary."""
    _clear_route_env(monkeypatch)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NVIDIA_API_KEY", "nv")
    monkeypatch.setenv("OPENROUTER_API_KEY", "or")
    s = Settings.from_env()
    assert [(r.provider, r.model) for r in s.routes] == [
        ("nvidia", "moonshotai/kimi-k3"),
        ("nvidia", "z-ai/glm-5.3"),
        ("nvidia", "z-ai/glm-5.3-flash"),
        ("openrouter", "nvidia/nemotron-3-ultra-550b-a55b:free"),
        ("nvidia", "nvidia/nemotron-3-ultra-550b-a55b"),
    ]
    # the unkeyed nous routes are skipped, not invented
    assert all(r.provider != "nous" for r in s.routes)
    assert (s.model, s.base_url, s.api_key) == (
        "moonshotai/kimi-k3", "https://integrate.api.nvidia.com/v1", "nv")


def test_review_model_pin_selects_in_set_route(tmp_path, monkeypatch):
    _clear_route_env(monkeypatch)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NVIDIA_API_KEY", "nv")
    s = Settings.from_env(model="z-ai/glm-5.3-flash")
    assert s.model == "z-ai/glm-5.3-flash"
    assert s.base_url == "https://integrate.api.nvidia.com/v1"
    assert s.routes[0].model == "z-ai/glm-5.3-flash"
    assert len(s.routes) > 1  # pinned primary still has the chain behind it


def test_review_model_outside_hermes_set_is_refused(tmp_path, monkeypatch):
    """A typo'd or invented model must fail loudly, never open a new provider."""
    _clear_route_env(monkeypatch)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NVIDIA_API_KEY", "nv")
    with pytest.raises(ValueError, match="not in the Hermes model set"):
        Settings.from_env(model="some/random-model")


def test_keyless_run_refuses_instead_of_silent_empty_key(tmp_path, monkeypatch):
    _clear_route_env(monkeypatch)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError, match="no route in the Hermes model set has a key"):
        Settings.from_env()


def test_explicit_base_url_pins_single_route(tmp_path, monkeypatch):
    """The one-off-experiment hatch: an explicit endpoint bypasses the chain."""
    _clear_route_env(monkeypatch)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("REVIEW_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("REVIEW_API_KEY", "k")
    s = Settings.from_env(model="m")
    assert (s.base_url, s.model, s.api_key) == ("https://example.invalid/v1", "m", "k")
    assert len(s.routes) == 1


def test_settings_scalar_overrides(tmp_path, monkeypatch):
    _clear_route_env(monkeypatch)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NVIDIA_API_KEY", "nv")
    s = Settings.from_env()
    assert s.min_confidence == 0.7
    assert s.allow_nits is False
    s2 = Settings.from_env(min_confidence=0.9, allow_nits=True)
    assert (s2.min_confidence, s2.allow_nits) == (0.9, True)
