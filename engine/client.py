"""LLM call with an on-disk response cache and rate-limit retry.

The cache (engine/cache.py) keys answers by
sha1(model + prompt_version + reasoning + messages). Iterating on the
gate (min_confidence, allow_nits) or dedupe needs zero new API calls;
bumping PROMPT_VERSION or changing the model invalidates the cache
automatically. The key carries the model id, so a route that answered is
cached under its own model and a fallback answer is never filed under the
primary's id — for a route group, under the member that actually answered.

Fallback: settings.routes is the Hermes-conformant chain (engine.config.ROUTES
mirrors ~/.hermes/config.yaml). Routes are tried in order with the same retry
policy; only the route that answers is billed and cached. If every route is
exhausted the last error propagates — never silently re-served from a
different model's cache.

Provider selection: OpenRouter serves one model from many providers at
different prices, and its default routing does not pick the cheapest.
OpenRouter routes are therefore pinned to the cheapest provider from the
live catalog (engine/providers.py) via the request's ``provider`` field;
a pin that cannot be served fails the request and the route chain — not
an unpriced substitute provider — handles it. A route group (a route
listing several models and, optionally, restricted upstream providers)
selects its concrete model per call the same way: the cheapest eligible
endpoint across all candidates carries the RPC, with the answer cached
under that model.

Batch: a ``:batch`` ref that wins the price ranking rides the
asynchronous Batch API (engine/batch.py) at ~50% per-token cost instead
of the synchronous endpoint, which 404s those refs. The transition is
per-call and price-driven — standard winner → sync RPC, batch winner →
submit/poll/file — with the same cap gate in front of both (an over-cap
batch is never submitted) and the same response cache behind both (a
retrieved batch answer is served at $0 by the member sweep ever after).
A batch still open when the wait budget expires falls through to the
next route like any other slow route; its claim is kept and the answer is
filed by reconcile() at the next chat() entry or ``python -m engine.batch``.

Cost cap: the blended rate of a priced candidate is checked against
Settings.max_blended_rate only when an RPC would actually be sent — after
the cache is consulted across EVERY group member (an already-paid answer
under any member bills $0 and dominates any priced RPC), because serving
a cached answer bills nothing and must never be discarded for today's
price. A known over-cap rate raises providers.OverBudgetError and the
route falls through; an unmeasurable price (catalog unreachable, no
eligible endpoint) degrades to an unpinned call — cost control is
best-effort where it cannot measure.

Retry: free-tier providers rate-limit aggressively and queue concurrent
requests by holding the connection open. The benchmark runs thousands of
calls, so transient failures (429/5xx/timeouts) are retried with
exponential backoff. Only successful responses are cached, so a retry
is never billed twice. Batch submissions are exempt from this retry
loop by design — a resubmit after an ambiguous failure is exactly the
duplicate the batch ledger exists to prevent (engine/batch.py).

A hard request timeout is mandatory, not defensive:
without it, a provider-side queue wedge blocks every worker thread in an
unbounded socket read — the run appears alive (0% CPU, no errors, no
output) while making zero progress, and only manual intervention breaks
it. The timeout lives on Settings (default 1200s, REVIEW_TIMEOUT_S
override) because it is a per-run property: medium-effort requests on
the largest real prompts were measured at 576.7s (14.2K-token prompt,
15.4K reasoning tokens), and higher effort levels take longer. A
timeout calibrated from a toy probe sits below real completion time and
converts every long request into timeout-retry churn.
"""
from __future__ import annotations

import logging
import random
import time

from . import batch, cache, providers
from .config import Route, Settings

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 6


def _resolve_target(route: Route, messages: list[dict],
                    ) -> tuple[str, str | None, float | None]:
    """The (model, provider_slug, blended_rate) this route attempt targets.

    Group routes (several configured models) price every candidate from
    the live catalog and pick the cheapest; a group with no eligible
    endpoint degrades to its first model, unpinned — a failed review
    costs more than an unoptimized one. Single-model routes resolve
    trivially and are pinned (and cap-checked) at call time.
    """
    if len(route.models) == 1 or not providers.is_openrouter(route.base_url):
        return route.model, None, None
    try:
        picked = providers.select_target(
            route.base_url, route.models, route.api_key or "",
            providers.estimate_prompt_tokens(messages), route.allowed_providers)
    except Exception as e:  # noqa: BLE001 — selection failure degrades, never aborts
        logger.warning("route group on %s failed to rank (%s) — running %s unpinned",
                       route.base_url, e, route.model)
        return route.model, None, None
    if picked is None:
        logger.warning(
            "route group on %s has no eligible endpoint — running %s unpinned",
            route.base_url, route.model)
        return route.model, None, None
    model, slug, rate = picked
    logger.info("route group on %s selected %s via %s ($%.2f/Mtok)",
                route.base_url, model, slug, rate * 1e6)
    return model, slug, rate


def _call_route(route: Route, messages: list[dict], settings: Settings,
                model: str, slug: str | None, rate: float | None,
                prompt_version: str) -> str:
    """One route, full retry policy. Raises the last error if exhausted."""
    from openai import OpenAI  # lazy: unit tests never need the SDK installed

    # Cap gate: after the cache check in chat(), so a cached answer is
    # never discarded for today's price. Known over-cap rate → refuse —
    # for batch targets this runs BEFORE any submission.
    providers.check_rate(rate, settings.max_blended_rate / 1_000_000)

    if model.endswith(":batch"):
        # A ``:batch`` ref cannot ride the sync endpoint (404 — verified
        # live); it goes through the Batch API at ~50% per-token cost.
        # The winner's slug pins the provider it was priced on; a target
        # without a slug re-resolves the pin from the batch catalog,
        # which also cap-checks it (OverBudgetError refuses).
        only = [slug] if slug is not None else None
        if only is None:
            pin = providers.provider_pin(
                route.base_url, model, route.api_key or "",
                providers.estimate_prompt_tokens(messages),
                allowed_providers=route.allowed_providers,
                max_rate=settings.max_blended_rate / 1_000_000)
            if pin is not None:
                only = pin["provider"]["only"]
        request_body: dict = {"messages": messages, "temperature": 0}
        if settings.reasoning:
            # OpenRouter unified reasoning param; unsupported models drop it.
            request_body["reasoning"] = {"effort": settings.reasoning}
        return batch.call(
            base_url=route.base_url, api_key=route.api_key or "", model=model,
            custom_id=cache.cache_key(model, prompt_version,
                                      settings.reasoning, messages),
            request_body=request_body, provider_only=only,
            wait_s=settings.batch_wait_s)

    client = OpenAI(base_url=route.base_url, api_key=route.api_key or "missing-key")
    kwargs = {"model": model, "messages": messages, "temperature": 0}
    extra_body: dict = {}
    if settings.reasoning:
        # OpenRouter unified reasoning param; unsupported models ignore it.
        extra_body["reasoning"] = {"effort": settings.reasoning}
    if slug is not None and not model.endswith(":free"):
        # Group winner: pin the provider it was priced on. ``:free``
        # winners stay unpinned — already zero-rated, and a pin would
        # strand the request if that provider drops the model.
        extra_body["provider"] = {"only": [slug], "allow_fallbacks": False}
    elif providers.is_openrouter(route.base_url):
        # Pin the cheapest provider from the live catalog; None = run
        # unpinned (see providers.provider_pin failure policy).
        pin = providers.provider_pin(
            route.base_url, model, route.api_key or "",
            providers.estimate_prompt_tokens(messages),
            allowed_providers=route.allowed_providers,
            max_rate=settings.max_blended_rate / 1_000_000)
        if pin is not None:
            extra_body.update(pin)
    if extra_body:
        kwargs["extra_body"] = extra_body

    last_err: Exception | None = None
    for attempt in range(MAX_ATTEMPTS):
        try:
            resp = client.chat.completions.create(**kwargs, timeout=settings.timeout_s)
            return resp.choices[0].message.content or ""
        except Exception as e:  # noqa: BLE001 — transient provider errors, retried
            last_err = e
            if attempt == MAX_ATTEMPTS - 1:
                raise
            time.sleep(min(2 ** attempt, 30) + random.random())
    raise last_err if last_err else RuntimeError("retry loop exited without a response")


def chat(messages: list[dict], settings: Settings, prompt_version: str) -> str:
    """Return the assistant message content, cached to data/cache/.

    Tries each route in settings.routes in order; the first to answer wins and
    is cached under its own model id. Falls through to the next route only on
    failure — a successful answer is never re-routed. For a group, any
    member's cached answer is served before ranking: it bills $0 and
    dominates any priced RPC, so a price flip reuses the already-paid
    answer instead of re-billing, and an over-cap winner never strands
    a free cached answer behind it. Open batch answers are reconciled
    on entry, so an answer that landed since the last call is filed (and
    served by this call's sweep) before anything new is billed.
    """
    routes = settings.routes or (
        Route(provider="legacy", base_url=settings.base_url,
              models=(settings.model,), api_key=settings.api_key),
    )
    or_route = next((r for r in routes
                     if providers.is_openrouter(r.base_url)), None)
    if or_route is not None:
        try:
            batch.reconcile(or_route.base_url, or_route.api_key)
        except Exception as e:  # noqa: BLE001 — ledger housekeeping never blocks
            logger.warning("batch reconcile failed (%s) — continuing", e)
    last_err: Exception | None = None
    for route in routes:
        for member in route.models:
            hit = cache.read(cache.cache_key(member, prompt_version,
                                             settings.reasoning, messages))
            if hit is not None:
                return hit
        try:
            model, slug, rate = _resolve_target(route, messages)
            content = _call_route(route, messages, settings, model, slug, rate,
                                  prompt_version)
        except Exception as e:  # noqa: BLE001 — try the next route in the chain
            last_err = e
            logger.warning("route %s@%s failed (%s) — trying next route",
                           route.model, route.provider, e)
            continue
        cache.write(cache.cache_key(model, prompt_version,
                                    settings.reasoning, messages), content)
        return content
    raise last_err if last_err else RuntimeError("no routes configured")
