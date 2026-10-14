"""LLM call with an on-disk response cache and rate-limit retry.

Cache key = sha1(model + prompt_version + reasoning + messages). Iterating on
the gate (min_confidence, allow_nits) or dedupe needs zero new API calls;
bumping PROMPT_VERSION or changing the model invalidates the cache
automatically. The key carries the model id, so a route that answered is
cached under its own model and a fallback answer is never filed under the
primary's id.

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
an unpriced substitute provider — handles it.

Retry: free-tier providers rate-limit aggressively and queue concurrent
requests by holding the connection open. The benchmark runs thousands of
calls, so transient failures (429/5xx/timeouts) are retried with
exponential backoff. Only successful responses are cached, so a retry
is never billed twice.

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

import hashlib
import json
import logging
import random
import time
from pathlib import Path

from . import providers
from .config import Route, Settings

logger = logging.getLogger(__name__)

CACHE_DIR = Path("data/cache")
MAX_ATTEMPTS = 6


def _cache_key(model: str, prompt_version: str, reasoning: str | None,
               messages: list[dict]) -> str:
    payload = json.dumps(messages, sort_keys=True)
    return hashlib.sha1(
        f"{model}::{prompt_version}::{reasoning}::{payload}".encode()).hexdigest()


def _cached(key: str) -> str | None:
    cache_file = CACHE_DIR / f"{key}.json"
    if cache_file.exists():
        return json.loads(cache_file.read_text())["content"]
    return None


def _call_route(route: Route, messages: list[dict], settings: Settings) -> str:
    """One route, full retry policy. Raises the last error if exhausted."""
    from openai import OpenAI  # lazy: unit tests never need the SDK installed

    client = OpenAI(base_url=route.base_url, api_key=route.api_key or "missing-key")
    kwargs = {"model": route.model, "messages": messages, "temperature": 0}
    extra_body: dict = {}
    if settings.reasoning:
        # OpenRouter unified reasoning param; unsupported models ignore it.
        extra_body["reasoning"] = {"effort": settings.reasoning}
    if providers.is_openrouter(route.base_url):
        # Pin the cheapest provider from the live catalog; None = run
        # unpinned (see providers.provider_pin failure policy).
        pin = providers.provider_pin(
            route.base_url, route.model, route.api_key or "",
            providers.estimate_prompt_tokens(messages))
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
    failure — a successful answer is never re-routed.
    """
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    routes = settings.routes or (
        Route(provider="legacy", base_url=settings.base_url,
              model=settings.model, api_key=settings.api_key),
    )
    last_err: Exception | None = None
    for route in routes:
        key = _cache_key(route.model, prompt_version, settings.reasoning, messages)
        hit = _cached(key)
        if hit is not None:
            return hit
        try:
            content = _call_route(route, messages, settings)
        except Exception as e:  # noqa: BLE001 — try the next route in the chain
            last_err = e
            logger.warning("route %s@%s failed (%s) — trying next route",
                           route.model, route.provider, e)
            continue
        (CACHE_DIR / f"{key}.json").write_text(json.dumps({"content": content}))
        return content
    raise last_err if last_err else RuntimeError("no routes configured")
