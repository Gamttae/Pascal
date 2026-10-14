"""Tests for cheapest-provider pinning (engine/providers.py).

The blended rate, eligibility filters, and the pin shape are the
contract; the catalog fetch is mocked so tests never touch the network.
"""
from __future__ import annotations

import pytest

from engine import providers


def _ep(name, prompt, completion, status=0, **extra):
    e = {"name": f"{name} | m-v", "provider_name": name, "status": status,
         "pricing": {"prompt": prompt, "completion": completion}}
    e.update(extra)
    return e


ENDPOINTS = {
    "data": {
        "endpoints": [
            _ep("PricyPrompt", "0.0000001", "0.0000001"),
            _ep("CheapBlend", "0.00000004", "0.00000012"),
            _ep("Expensive", "0.000001", "0.000001"),
        ]
    }
}


@pytest.fixture(autouse=True)
def clear_catalog_cache():
    providers._catalog_cache.clear()
    yield
    providers._catalog_cache.clear()


# ── blended rate ──────────────────────────────────────────────────────

def test_blended_rate_equal_weights():
    assert providers.blended_rate({"prompt": "0.0000002", "completion": "0.0000004"}) == 0.0000003


@pytest.mark.parametrize("pricing", [
    {}, {"prompt": "x", "completion": "y"}, {"prompt": None, "completion": None}, None,
])
def test_blended_rate_unpriced_returns_none(pricing):
    assert providers.blended_rate(pricing) is None


@pytest.mark.parametrize("rate", ["NaN", "Infinity", "-Infinity", 10**400])
def test_blended_rate_rejects_non_finite_and_overflow(rate):
    """NaN compares false against everything, so a NaN-priced candidate
    would silently win the min(); an oversized int overflows float()."""
    assert providers.blended_rate({"prompt": rate, "completion": rate}) is None


def test_nan_first_does_not_poison_selection():
    """A non-finite first candidate must not stay selected against a
    later finite one."""
    eps = [_ep("Invalid", "NaN", "NaN"), _ep("Valid", "0.0000001", "0.0000001")]
    assert providers.cheapest_provider_slug(eps) == "Valid"


# ── provider slug ─────────────────────────────────────────────────────

def test_provider_slug_prefers_provider_name():
    assert providers._provider_slug({"provider_name": "Sail Research", "name": "Sail Research | v"}) == "Sail Research"


def test_provider_slug_falls_back_to_name_prefix():
    assert providers._provider_slug({"name": "StreamLake | z-ai/glm-5.3-flash-20260826"}) == "StreamLake"
    assert providers._provider_slug({"name": "StreamLake"}) == "StreamLake"


def test_provider_slug_none_when_unidentifiable():
    assert providers._provider_slug({}) is None
    assert providers._provider_slug({"name": "   "}) is None


# ── eligibility: status, capacity, price ──────────────────────────────

def test_cheapest_slug_picks_lowest_blend():
    assert providers.cheapest_provider_slug(ENDPOINTS["data"]["endpoints"]) == "CheapBlend"


def test_disrupted_provider_is_skipped():
    """status != 0 plus allow_fallbacks: false strands the request; the
    cheapest live endpoint for the benchmark model is currently -2, so
    this filter is load-bearing."""
    eps = [_ep("CheapButDisrupted", "0.00000001", "0.00000001", status=-2),
           _ep("Healthy", "0.0000001", "0.0000001")]
    assert providers.cheapest_provider_slug(eps) == "Healthy"


def test_all_disrupted_returns_none():
    eps = [_ep("A", "0.00000001", "0.00000001", status=-2)]
    assert providers.cheapest_provider_slug(eps) is None


def test_unpriced_and_slugless_skipped():
    eps = ENDPOINTS["data"]["endpoints"] + [
        {"pricing": {"prompt": "0", "completion": "0"}},        # no slug
        _ep("NoPrice", None, None) | {"pricing": {}},           # unpriced
    ]
    assert providers.cheapest_provider_slug(eps) == "CheapBlend"


def test_capacity_moves_pin_to_provider_that_fits():
    """Providers serve the same model at different context sizes; a pin
    on a too-small provider fails outright when fallbacks are off."""
    eps = [_ep("Small", "0.00000001", "0.00000001", context_length=4096),
           _ep("Large", "0.0000001", "0.0000001", context_length=200000)]
    small_prompt = providers.estimate_prompt_tokens(
        [{"role": "user", "content": "x" * 300}])            # ~100 tokens
    big_prompt = providers.estimate_prompt_tokens(
        [{"role": "user", "content": "x" * 60000}])          # ~20000 tokens
    assert providers.cheapest_provider_slug(eps, small_prompt) == "Small"
    assert providers.cheapest_provider_slug(eps, big_prompt) == "Large"


def test_capacity_too_small_everywhere_drops_pin():
    eps = [_ep("A", "0.00000001", "0.00000001", context_length=4096)]
    big_prompt = providers.estimate_prompt_tokens([{"role": "user", "content": "x" * 60000}])
    assert providers.cheapest_provider_slug(eps, big_prompt) is None


def test_capacity_uses_stricter_of_two_fields():
    ep = _ep("A", "0.00000001", "0.00000001",
             context_length=200000, max_prompt_tokens=4096)
    assert providers._usable_capacity(ep) == 4096
    assert not providers._capacity_fits(ep, 4000)


@pytest.mark.parametrize("capacity", [None, "1048576", 0, True, 1048576.5])
def test_unusable_capacity_field_treated_as_unstated(capacity):
    """Only real ints act; malformed fields leave the endpoint eligible
    rather than filtering on data the payload does not provide."""
    ep = _ep("A", "0.00000001", "0.00000001", context_length=capacity)
    assert providers._usable_capacity(ep) is None
    assert providers._capacity_fits(ep, 10**6)


def test_capacity_boundary_at_margin():
    ep = _ep("A", "0.00000001", "0.00000001", context_length=10000)
    assert providers._capacity_fits(ep, 9000)     # 10000 * 0.9 == 9000
    assert not providers._capacity_fits(ep, 9001)


# ── prompt-size estimate ──────────────────────────────────────────────

def test_estimate_prompt_tokens_conservative():
    msgs = [{"role": "user", "content": "x" * 3000}]
    est = providers.estimate_prompt_tokens(msgs)
    assert est == 1000                              # chars/3


def test_estimate_prompt_tokens_multimodal_content():
    msgs = [{"role": "user", "content": [{"type": "text", "text": "y" * 90}]}]
    assert providers.estimate_prompt_tokens(msgs) > 0


def test_estimate_prompt_tokens_empty():
    assert providers.estimate_prompt_tokens([]) == 0
    assert providers.estimate_prompt_tokens([{"role": "user"}]) == 0


# ── the pin ───────────────────────────────────────────────────────────

def test_provider_pin_shape_and_selection(monkeypatch):
    monkeypatch.setattr(providers, "fetch_endpoints",
                        lambda base_url, model, api_key: ENDPOINTS["data"]["endpoints"])
    pin = providers.provider_pin("https://openrouter.ai/api/v1", "m/x", "k")
    assert pin == {"provider": {"only": ["CheapBlend"], "allow_fallbacks": False}}


def test_provider_pin_caches_per_model(monkeypatch):
    calls = []
    def fake_fetch(base_url, model, api_key):
        calls.append(model)
        return ENDPOINTS["data"]["endpoints"]
    monkeypatch.setattr(providers, "fetch_endpoints", fake_fetch)
    for _ in range(3):
        providers.provider_pin("https://openrouter.ai/api/v1", "m/x", "k")
    assert calls == ["m/x"]  # one catalog fetch, then served from cache


def test_provider_pin_reselects_without_refetch(monkeypatch):
    """Eligibility is re-evaluated per call against the cached catalog —
    a prompt-size change re-selects with no second fetch."""
    fetches = []
    eps = [_ep("Small", "0.00000001", "0.00000001", context_length=4096),
           _ep("Large", "0.0000001", "0.0000001", context_length=200000)]
    monkeypatch.setattr(
        providers, "fetch_endpoints",
        lambda *a: (fetches.append(1), eps)[1])
    small = providers.provider_pin("https://openrouter.ai/api/v1", "m/x", "k", 100)
    big = providers.provider_pin("https://openrouter.ai/api/v1", "m/x", "k", 10**6)
    assert small is not None and small["provider"]["only"] == ["Small"]
    assert big is None
    assert len(fetches) == 1


def test_provider_pin_free_model_never_pinned(monkeypatch):
    def fail(*a, **kw):
        raise AssertionError("catalog must not be queried for :free models")
    monkeypatch.setattr(providers, "fetch_endpoints", fail)
    assert providers.provider_pin("https://openrouter.ai/api/v1", "m/x:free", "k") is None


def test_provider_pin_none_when_catalog_empty(monkeypatch):
    monkeypatch.setattr(providers, "fetch_endpoints", lambda *a, **kw: [])
    assert providers.provider_pin("https://openrouter.ai/api/v1", "m/x", "k") is None


def test_catalog_model_id_strips_suffix():
    assert providers._catalog_model_id("z-ai/glm-5.3-flash:floor") == "z-ai/glm-5.3-flash"
    assert providers._catalog_model_id("z-ai/glm-5.3-flash") == "z-ai/glm-5.3-flash"


def test_is_openrouter():
    assert providers.is_openrouter("https://openrouter.ai/api/v1")
    assert not providers.is_openrouter("https://integrate.api.nvidia.com/v1")
