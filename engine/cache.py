"""The on-disk response cache: one owner for the key and the file format.

Cache key = sha1(model + prompt_version + reasoning + messages). Iterating
on the gate (min_confidence, allow_nits) or dedupe needs zero new API
calls; bumping PROMPT_VERSION or changing the model invalidates the
cache automatically. The key carries the model id, so a route that
answered is cached under its own model and a fallback answer is never
filed under the primary's id.

The batch pipeline (engine/batch.py) reuses the same key as its request
identity (``custom_id``), so a retrieved batch answer files under exactly
the key chat() would have used — the member sweep in client.chat then
serves it at $0, and no separate key space can drift.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

CACHE_DIR = Path("data/cache")


def cache_key(model: str, prompt_version: str, reasoning: str | None,
              messages: list[dict]) -> str:
    payload = json.dumps(messages, sort_keys=True)
    return hashlib.sha1(
        f"{model}::{prompt_version}::{reasoning}::{payload}".encode()).hexdigest()


def read(key: str) -> str | None:
    cache_file = CACHE_DIR / f"{key}.json"
    if cache_file.exists():
        return json.loads(cache_file.read_text())["content"]
    return None


def write(key: str, content: str) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    (CACHE_DIR / f"{key}.json").write_text(json.dumps({"content": content}))
