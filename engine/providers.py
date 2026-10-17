"""Cheapest-provider routing for OpenRouter routes.

OpenRouter serves one model from many providers at different prices, and
its default routing picks its own preferred provider — not the cheapest.
A ``:floor`` model slug pins the cheapest *quantization* on the default
provider; it does not select a provider, which is why the benchmark kept
billing the default route. The supported mechanism is the top-level
``provider`` body field: ``{"only": [slug], "allow_fallbacks": false}``.

The catalog is ``GET {base_url}/models/{model}/endpoints`` — every
provider serving the model with its own per-token pricing. It keys on
the FULL model ref: variant suffixes own their endpoint lists
(``:free``, ``:floor`` and ``:batch`` each serve a different — for
:batch, half-price — provider set; verified live), and a variant with
an empty catalog simply does not rank rather than inheriting the base
id's prices (the incident where a free variant priced at the paid
base's $1.08/Mtok). The pin picks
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

Route groups rank one level up on the same rules: a route may list
several models (and optionally restrict the upstream providers), and the
blended rate of each candidate's cheapest eligible endpoint decides
which model+provider pair carries the RPC. Equal rates — several free
models, for instance — break on the endpoint's reported latency (lower
wins), then throughput (higher wins): the ``latency_last_30m`` /
``throughput_last_30m`` p50 stats (a flat ``latency``/``throughput``
number is honored too); endpoints that do not report the metadata rank
last, and a full tie keeps the configured candidate order. Because the
cheapest candidate is picked first, a cap (MAX_BLENDED_RATE)
only needs to be checked against that minimum: if even the cheapest is
above the cap, every candidate is, and the route refuses (OverBudgetError)
rather than silently overbilling.

``allow_fallbacks: false`` is deliberate: a silent provider substitution
would bill a provider nobody chose (the incident-2 failure mode).
Reliability comes from the route chain in client.chat — a pin that
cannot be served fails the request and the next route runs.

Failure policy: a catalog fetch that fails (offline, 401, 404, unknown
model) — and a catalog with no eligible endpoint — degrades to an
unpinned call with a warning. Cost control is best-effort — a failed
review costs more than a pricier provider. The cap is the exception in
one direction only: when the catalog is readable and the price is known
to exceed the cap, the route refuses; an unmeasurable price never blocks
a call.

Caching: the catalog is fetched at most once per (base_url, model) per
TTL window (default 1h). Empty results are cached too — a model that is
not on OpenRouter 404s on every call otherwise, and a transient catalog
failure costs at most one hour of unpinned routing before self-healing.
Eligibility is re-evaluated per request against the cached catalog, so a
prompt-size change re-selects without a re-fetch. A group's per-model
fetches run in a bounded parallel burst, so a cold cache against a dead
API costs one timeout window, not one per candidate.
"""
from __future__ import annotations

import json
import logging
import math
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import NamedTuple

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

# Upper bound on the parallel endpoints burst for a route group's cold
# cache — one dead API costs one timeout window, not one per candidate.
_MAX_PARALLEL_FETCHES = 8

# (base_url, model) -> (fetched_at, endpoints payload)
_catalog_cache: dict[tuple[str, str], tuple[float, list[dict]]] = {}


class OverBudgetError(Exception):
    """A known blended rate exceeds the configured max — the route refuses."""


class ModelOffer(NamedTuple):
    """One candidate model's cheapest eligible endpoint, for ranking.

    ``throughput`` (tokens/s) and ``latency`` (ms) are the endpoint's
    reported p50 stats and are ``None`` when the upstream does not
    publish them — not all providers do. ``order`` is the model's
    position in the configured list, the final deterministic tie-break.
    """

    model: str
    provider: str
    rate: float
    throughput: float | None
    latency: float | None
    order: int


def is_openrouter(base_url: str) -> bool:
    """Whether a route endpoint speaks the OpenRouter API."""
    return "openrouter.ai" in base_url


def fetch_endpoints(base_url: str, model: str, api_key: str) -> list[dict]:
    """Every OpenRouter provider serving ``model``, or [] if unknown.

    ``model`` is used verbatim as the catalog key: variants own their
    endpoint lists (``:free``, ``:floor``, ``:batch``), so stripping a
    suffix would read the base id's catalog and misprice the variant.

    ANY failure — network, parse, or an unexpected payload shape (valid
    JSON that is not an object, a ``data`` field that is not a dict) —
    degrades to [] with a warning, enforcing the documented policy ("a
    catalog fetch that fails degrades to an unpinned call") at the one
    place every caller goes through. The catalog is best-effort
    metadata; it must never abort a run. Only OverBudgetError — a KNOWN
    price refusing the route — is raised anywhere in this module, and it
    never originates here.
    """
    url = f"{base_url.rstrip('/')}/models/{model}/endpoints"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {api_key}"})
    try:
        with urllib.request.urlopen(req, timeout=_FETCH_TIMEOUT_S) as resp:
            data = json.loads(resp.read())
        endpoints = data.get("data", {}).get("endpoints", [])
        return endpoints if isinstance(endpoints, list) else []
    except Exception as e:  # noqa: BLE001 — any fetch failure degrades to unpinned
        logger.warning(
            "provider catalog fetch failed for %s (%s) — routing unpinned", url, e)
        return []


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


def _meta_float(value) -> float | None:
    """Coerce endpoint latency/throughput metadata to a usable float.

    Non-finite or negative values are nonsense for a rate/time and are
    treated as absent, so garbage can never win a tie-break it should
    not even enter.
    """
    try:
        v = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if math.isfinite(v) and v >= 0 else None


def _endpoint_latency(endpoint: dict) -> float | None:
    """Median latency (ms) over the last 30m window, or None.

    The live payload reports ``latency_last_30m`` percentiles; a flat
    ``latency`` number is honored as a fallback shape. Metadata absence
    is normal — not every upstream publishes it.
    """
    flat = _meta_float(endpoint.get("latency"))
    if flat is not None:
        return flat
    stats = endpoint.get("latency_last_30m")
    if isinstance(stats, dict):
        return _meta_float(stats.get("p50"))
    return None


def _endpoint_throughput(endpoint: dict) -> float | None:
    """Median throughput (tokens/s) over the last 30m window, or None."""
    flat = _meta_float(endpoint.get("throughput"))
    if flat is not None:
        return flat
    stats = endpoint.get("throughput_last_30m")
    if isinstance(stats, dict):
        return _meta_float(stats.get("p50"))
    return None


def check_rate(rate: float | None, max_rate: float | None) -> None:
    """Refuse a known blended rate above the cap (per-token units).

    ``None`` on either side means "no price known" or "no cap set" —
    an unmeasurable price never blocks a call (see failure policy).
    """
    if rate is None or max_rate is None:
        return
    if rate > max_rate:
        raise OverBudgetError(
            f"cheapest blended rate ${rate * 1e6:.2f}/Mtok exceeds "
            f"MAX_BLENDED_RATE ${max_rate * 1e6:.2f}/Mtok")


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


def _endpoint_candidates(endpoints, est_prompt_tokens: int | None = None,
                         allowed_providers=()
                         ) -> list[tuple[float, float | None, float | None, str]]:
    """Eligible endpoints as ``(rate, latency, throughput, slug)`` tuples,
    in catalog order.

    Eligibility = has a slug, ``status`` 0, a finite blended rate, a
    member of ``allowed_providers`` when that allowlist is non-empty
    (matched case-insensitively — the catalog's provider names are
    display-cased), and stated capacity that fits the estimated prompt.
    The price cap is checked separately against the selected minimum:
    the cheapest candidate decides it for the whole set.
    """
    approved = None
    if allowed_providers:
        approved = {
            str(p).strip().lower() for p in allowed_providers if str(p or "").strip()
        } or None
    candidates = []
    for e in endpoints or []:
        if not isinstance(e, dict):
            continue
        slug = _provider_slug(e)
        if slug is None or e.get("status"):
            continue
        if approved is not None and slug.lower() not in approved:
            continue
        rate = blended_rate(e.get("pricing") or {})
        if rate is None:
            continue
        if est_prompt_tokens is not None and not _capacity_fits(e, est_prompt_tokens):
            continue
        candidates.append((rate, _endpoint_latency(e),
                           _endpoint_throughput(e), slug))
    return candidates


def _speed_key(rate: float, latency: float | None, throughput: float | None
               ) -> tuple[float, float, float]:
    """Cheapest first; equal prices break on the faster endpoint.

    Lower latency wins, then higher throughput; unreported metadata
    ranks last (evidence beats the unknown).
    """
    return (rate,
            latency if latency is not None else math.inf,
            -throughput if throughput is not None else math.inf)


def cheapest_provider_slug(endpoints, est_prompt_tokens: int | None = None,
                           allowed_providers=(),
                           max_rate: float | None = None) -> str | None:
    """The cheapest eligible provider slug, or None if none is eligible.

    Eligible = has a slug, ``status`` 0 (a disrupted provider plus
    ``allow_fallbacks: false`` strands the request), a finite blended
    rate, an allowed upstream when the allowlist is non-empty, and
    stated capacity that fits the estimated prompt. Price ties break on
    latency then throughput (see ``_speed_key``). Raises OverBudgetError
    when the winner's rate is above ``max_rate`` — the cap is only ever
    compared against the cheapest candidate, since no other can be
    cheaper.
    """
    candidates = _endpoint_candidates(endpoints, est_prompt_tokens, allowed_providers)
    if not candidates:
        return None
    best_rate, latency, throughput, slug = min(
        candidates, key=lambda c: _speed_key(*c[:3]))
    check_rate(best_rate, max_rate)
    return slug


def _catalogs(base_url: str, models: list[str], api_key: str) -> dict[str, list[dict]]:
    """Endpoints per model, one fetch per cold (base_url, model), parallel.

    Shares ``_catalog_cache`` with the single-model pin path; empty
    results are cached too, so a model that is not on OpenRouter does
    not re-fetch on every call.
    """
    now = time.monotonic()
    catalogs, cold = {}, []
    for m in models:
        cached = _catalog_cache.get((base_url, m))
        if cached is not None and now - cached[0] < CATALOG_TTL_S:
            catalogs[m] = cached[1]
        else:
            cold.append(m)
    if cold:
        with ThreadPoolExecutor(
                max_workers=min(_MAX_PARALLEL_FETCHES, len(cold))) as ex:
            fetched = list(ex.map(
                lambda m: (m, fetch_endpoints(base_url, m, api_key)), cold))
        for m, endpoints in fetched:
            _catalog_cache[(base_url, m)] = (time.monotonic(), endpoints)
            catalogs[m] = endpoints
    return catalogs


def select_target(base_url: str, models, api_key: str,
                  est_prompt_tokens: int | None = None,
                  allowed_providers=()) -> tuple[str, str, float] | None:
    """The cheapest ``(model, provider_slug, rate)`` across a route group.

    Each candidate model's endpoints are fetched (TTL-cached, bounded
    parallel) and filtered to the eligible set; each model contributes
    its cheapest eligible endpoint, and the group winner is the cheapest
    of those. Price ties break on latency, then throughput, then the
    model's configured order — see ``ModelOffer``. ``None`` when no
    candidate has an eligible endpoint (callers fall back to the group's
    first model, unpinned). The price cap is deliberately NOT applied
    here: selection runs before the response cache is consulted, and a
    cached answer must never be discarded because today's price is high
    — the cap gates the actual RPC (``check_rate``) in client._call_route.
    """
    refs = list(dict.fromkeys(
        str(m).strip() for m in models if str(m or "").strip()))
    if not refs:
        return None
    catalogs = _catalogs(base_url, refs, api_key)
    offers = []
    for order, model in enumerate(refs):
        candidates = _endpoint_candidates(
            catalogs.get(model), est_prompt_tokens, allowed_providers)
        if not candidates:
            continue
        rate, latency, throughput, slug = min(
            candidates, key=lambda c: _speed_key(*c[:3]))
        offers.append(ModelOffer(model, slug, rate, throughput, latency, order))
    if not offers:
        return None
    best = min(offers, key=lambda o: (*_speed_key(o.rate, o.latency, o.throughput),
                                      o.order))
    return best.model, best.provider, best.rate


def provider_pin(base_url: str, model: str, api_key: str,
                 est_prompt_tokens: int | None = None,
                 allowed_providers=(), max_rate: float | None = None) -> dict | None:
    """The ``provider`` body fragment pinning the cheapest provider, or None.

    Cached per (base_url, model) for CATALOG_TTL_S; eligibility is
    re-evaluated per call against the cached catalog, so a prompt-size
    change re-selects without a re-fetch. Returns None — never a pin —
    for ``:free`` models (already zero-rated; no provider choice to
    make) and whenever the catalog is unavailable or has no eligible
    endpoint; callers then run unpinned. Raises OverBudgetError when the
    cheapest eligible provider is priced above ``max_rate`` — a known
    over-cap price refuses the route instead of silently overbilling.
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
    slug = cheapest_provider_slug(endpoints, est_prompt_tokens,
                                  allowed_providers, max_rate)
    if slug is None:
        return None
    return {"provider": {"only": [slug], "allow_fallbacks": False}}
