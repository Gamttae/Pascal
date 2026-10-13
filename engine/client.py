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
