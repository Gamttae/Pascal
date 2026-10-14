"""Cheapest-provider routing for OpenRouter routes.

OpenRouter serves one model from many providers at different prices, and
its default routing picks its own preferred provider — not the cheapest.
A ``:floor`` model slug pins the cheapest *quantization* on the default
provider; it does not select a provider, which is why the benchmark kept
billing the default route. The supported mechanism is the top-level
``provider`` body field: ``{"only": [slug], "allow_fallbacks": false}``.

The catalog is ``GET {base_url}/models/{model}/endpoints`` — every
provider serving the model with its own per-token pricing. The pin picks
the cheapest by blended rate: equal weight on prompt and completion
price. Equal weights match the measured workload: the largest real
prompts were 14.2K tokens in / 15.4K out (reasoning is billed as
completion on OpenRouter), i.e. ~1:1, and for the benchmark model the
winner is cheapest on both dimensions, so the ranking is insensitive to
the exact split.

Eligibility, before price is compared:

- ``status`` must be 0. A disrupted provider plus ``allow_fallbacks:
  false`` strands the request — the cheapest live endpoint for the
  benchmark model is currently ``-2``, so this filter is load-bearing,
  not defensive.
- Stated capacity (``min(max_prompt_tokens, context_length)``) must fit
  the estimated prompt at a 90% budget margin. Providers genuinely
  serve the same model at different context sizes; a pin on a provider
  too small for the prompt fails outright when fallbacks are disabled.
  Endpoints that state no capacity stay eligible — the filter acts only
  on data the payload provides.
- Pricing must be finite. ``float("NaN")`` parses, and NaN comparisons
  are always false, so a NaN-priced candidate would silently win the
  ``min``; an oversized integer rate overflows ``float()``.

``allow_fallbacks: false`` is deliberate: a silent provider substitution
would bill a provider nobody chose (the incident-2 failure mode).
Reliability comes from the route chain in client.chat — a pin that
cannot be served fails the request and the next route runs.

Failure policy: a catalog fetch that fails (offline, 401, 404, unknown
model) — and a catalog with no eligible endpoint — degrades to an
unpinned call with a warning. Cost control is best-effort — a failed
review costs more than a pricier provider.

Caching: the catalog is fetched at most once per (base_url, model) per
TTL window (default 1h). Empty results are cached too — a model that is
not on OpenRouter 404s on every call otherwise, and a transient catalog
failure costs at most one hour of unpinned routing before self-healing.
Eligibility is re-evaluated per request against the cached catalog, so a
prompt-size change re-selects without a re-fetch.
"""
from __future__ import annotations

import json
import logging
import math
import time
import urllib.error
import urllib.request

logger = logging.getLogger(__name__)

# Equal-weight blend — see module docstring for why.
_PROMPT_WEIGHT = 0.5
_COMPLETION_WEIGHT = 0.5

# Usable fraction of a stated capacity. The prompt-size estimate is a
# chars-per-token heuristic and undercounts some tokenizers, so the
# budget is applied below the stated ceiling.
CAPACITY_MARGIN = 0.9

# Conservative chars-per-token for capacity estimation: code is denser
# than English prose (~4 chars/token), and overestimating the prompt
# only moves the pin to a roomier provider.
_CHARS_PER_TOKEN = 3

# Catalog freshness window, seconds. Prices change on outages and
# contract changes, not on a clock; an hour bounds staleness cheaply.
CATALOG_TTL_S = 3600.0

_FETCH_TIMEOUT_S = 30.0

# (base_url, model) -> (fetched_at, endpoints payload)
_catalog_cache: dict[tuple[str, str], tuple[float, list[dict]]] = {}


def is_openrouter(base_url: str) -> bool:
    """Whether a route endpoint speaks the OpenRouter API."""
    return "openrouter.ai" in base_url


def _catalog_model_id(model: str) -> str:
    """The catalog keys on the base model id; ``:floor``-style suffixes
    are routing hints, not catalog keys."""
    return model.split(":", 1)[0]


def fetch_endpoints(base_url: str, model: str, api_key: str) -> list[dict]:
    """Every OpenRouter provider serving ``model``, or [] if unknown."""
    url = f"{base_url.rstrip('/')}/models/{_catalog_model_id(model)}/endpoints"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {api_key}"})
    try:
        with urllib.request.urlopen(req, timeout=_FETCH_TIMEOUT_S) as resp:
            data = json.loads(resp.read())
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as e:
        logger.warning(
            "provider catalog fetch failed for %s (%s) — routing unpinned", url, e)
        return []
    endpoints = data.get("data", {}).get("endpoints", [])
    return endpoints if isinstance(endpoints, list) else []


def blended_rate(pricing: dict) -> float | None:
    """Equal-weight prompt/completion blend per token, or None if unusable.

    Non-finite component prices and a non-finite blend are rejected:
    NaN compares false against everything, so a NaN-priced candidate
    would silently win the min().
    """
    try:
        p = float(pricing["prompt"])
        c = float(pricing["completion"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if not (math.isfinite(p) and math.isfinite(c)):
        return None
    blend = _PROMPT_WEIGHT * p + _COMPLETION_WEIGHT * c
    return blend if math.isfinite(blend) else None


def _provider_slug(endpoint: dict) -> str | None:
    """The provider slug for a ``provider.only`` pin.

    The catalog's dedicated field is ``provider_name`` (``StreamLake``,
    ``Sail Research``); ``name`` is ``<provider> | <model variant>`` and
    is the fallback when the field is absent.
    """
    slug = endpoint.get("provider_name")
    if isinstance(slug, str) and slug.strip():
        return slug.strip()
    name = endpoint.get("name")
    if isinstance(name, str) and name.strip():
        return name.split(" | ", 1)[0].strip()
    return None


def _usable_capacity(endpoint: dict) -> int | None:
    """The endpoint's stated prompt capacity, or None when unstated.

    ``min(max_prompt_tokens, context_length)`` — the stricter of the two.
    Only positive real ints count (a bool is an int in Python, and zero
    is a sentinel, not a capacity); a malformed field is treated as
    unstated so the filter acts only on data the payload actually
    provides.
    """
    values = []
    for field in ("max_prompt_tokens", "context_length"):
        v = endpoint.get(field)
        if isinstance(v, bool) or not isinstance(v, int) or v <= 0:
            continue
        values.append(v)
    return min(values) if values else None


def _capacity_fits(endpoint: dict, est_prompt_tokens: int) -> bool:
    """Whether the stated capacity fits the estimated prompt.

    Unstated capacity stays eligible (best-effort, consistent with the
    rest of the module); the margin guards the crude estimate.
    """
    capacity = _usable_capacity(endpoint)
    if capacity is None:
        return True
    return capacity * CAPACITY_MARGIN >= est_prompt_tokens


def estimate_prompt_tokens(messages: list[dict]) -> int:
    """Conservative prompt-size estimate for capacity matching.

    Chars/3 — code is denser than English prose (~4 chars/token), so a
    smaller divisor overestimates. Overestimating only moves the pin to
    a roomier provider; it never strands a request on a too-small one.
    """
    chars = 0
    for m in messages:
        content = m.get("content") or ""
        chars += len(content) if isinstance(content, str) else len(json.dumps(content))
    return chars // _CHARS_PER_TOKEN


def cheapest_provider_slug(endpoints: list[dict],
                           est_prompt_tokens: int | None = None) -> str | None:
    """The cheapest eligible provider slug, or None if none is eligible.

    Eligible = has a slug, ``status`` 0 (a disrupted provider plus
    ``allow_fallbacks: false`` strands the request), a finite blended
    rate, and stated capacity that fits the estimated prompt.
    """
    candidates = []
    for e in endpoints:
        if not isinstance(e, dict):
            continue
        slug = _provider_slug(e)
        if slug is None or e.get("status"):
            continue
        rate = blended_rate(e.get("pricing") or {})
        if rate is None:
            continue
        if est_prompt_tokens is not None and not _capacity_fits(e, est_prompt_tokens):
            continue
        candidates.append((rate, slug))
    if not candidates:
        return None
    return min(candidates)[1]


def provider_pin(base_url: str, model: str, api_key: str,
                 est_prompt_tokens: int | None = None) -> dict | None:
    """The ``provider`` body fragment pinning the cheapest provider, or None.

    Cached per (base_url, model) for CATALOG_TTL_S; eligibility is
    re-evaluated per call against the cached catalog, so a prompt-size
    change re-selects without a re-fetch. Returns None — never a pin —
    for ``:free`` models (already zero-rated; no provider choice to
    make) and whenever the catalog is unavailable or has no eligible
    endpoint; callers then run unpinned.
    """
    if model.endswith(":free"):
        return None
    key = (base_url, model)
    now = time.monotonic()
    cached = _catalog_cache.get(key)
    if cached is not None and now - cached[0] < CATALOG_TTL_S:
        endpoints = cached[1]
    else:
        endpoints = fetch_endpoints(base_url, model, api_key)
        _catalog_cache[key] = (now, endpoints)
    slug = cheapest_provider_slug(endpoints, est_prompt_tokens)
    if slug is None:
        return None
    return {"provider": {"only": [slug], "allow_fallbacks": False}}
