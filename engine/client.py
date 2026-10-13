"""LLM call with an on-disk response cache and rate-limit retry.

Cache key = sha1(model + prompt_version + reasoning + messages). Iterating on
the gate (min_confidence, allow_nits) or dedupe needs zero new API calls;
bumping PROMPT_VERSION or changing the model invalidates the cache
automatically.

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
import random
import time
from pathlib import Path

from .config import Settings

CACHE_DIR = Path("data/cache")
MAX_ATTEMPTS = 6


def _cache_key(model: str, prompt_version: str, reasoning: str | None,
               messages: list[dict]) -> str:
    payload = json.dumps(messages, sort_keys=True)
    return hashlib.sha1(
        f"{model}::{prompt_version}::{reasoning}::{payload}".encode()).hexdigest()


def chat(messages: list[dict], settings: Settings, prompt_version: str) -> str:
    """Return the assistant message content, cached to data/cache/."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    key = _cache_key(settings.model, prompt_version, settings.reasoning, messages)
    cache_file = CACHE_DIR / f"{key}.json"
    if cache_file.exists():
        return json.loads(cache_file.read_text())["content"]

    from openai import OpenAI  # lazy: unit tests never need the SDK installed

    client = OpenAI(base_url=settings.base_url, api_key=settings.api_key or "missing-key")
    kwargs = {"model": settings.model, "messages": messages, "temperature": 0}
    if settings.reasoning:
        # OpenRouter unified reasoning param; unsupported models ignore it.
        kwargs["extra_body"] = {"reasoning": {"effort": settings.reasoning}}

    last_err: Exception | None = None
    for attempt in range(MAX_ATTEMPTS):
        try:
            resp = client.chat.completions.create(**kwargs, timeout=settings.timeout_s)
            break
        except Exception as e:  # noqa: BLE001 — transient provider errors, retried
            last_err = e
            if attempt == MAX_ATTEMPTS - 1:
                raise
            time.sleep(min(2 ** attempt, 30) + random.random())
    content = resp.choices[0].message.content or ""
    cache_file.write_text(json.dumps({"content": content}))
    return content
