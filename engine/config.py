"""Runtime configuration for the review spike.

Loads a plain KEY=VALUE .env (no shell semantics) into os.environ without
overwriting real environment variables, then resolves settings. The API key
is never logged or printed.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "z-ai/glm-5.3-flash"


def load_dotenv(path: str | Path = ".env") -> None:
    """Load KEY=VALUE lines from .env into os.environ. Real env wins."""
    p = Path(path)
    if not p.exists():
        return
    for raw in p.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key.strip(), value)


@dataclass(frozen=True)
class Settings:
    """Everything one review run needs. Explicit args override env/.env."""

    base_url: str
    api_key: str
    model: str
    min_confidence: float
    allow_nits: bool
    reasoning: str | None = None  # low|medium|high; None = provider default
    timeout_s: float = 1200.0  # per-request LLM timeout; see client.py

    @classmethod
    def from_env(
        cls,
        model: str | None = None,
        min_confidence: float | None = None,
        allow_nits: bool | None = None,
        reasoning: str | None = None,
        timeout_s: float | None = None,
    ) -> "Settings":
        load_dotenv()
        return cls(
            base_url=os.environ.get("REVIEW_BASE_URL") or DEFAULT_BASE_URL,
            api_key=os.environ.get("REVIEW_API_KEY") or os.environ.get("OPENROUTER_API_KEY") or '',
            model=model or os.environ.get("REVIEW_MODEL") or DEFAULT_MODEL,
            min_confidence=(
                min_confidence
                if min_confidence is not None
                else float(os.environ.get("REVIEW_MIN_CONFIDENCE", "0.7"))
            ),
            allow_nits=(
                allow_nits
                if allow_nits is not None
                else os.environ.get("REVIEW_ALLOW_NITS", "false").lower() == "true"
            ),
            reasoning=reasoning or os.environ.get("REVIEW_REASONING") or None,
            timeout_s=(
                timeout_s
                if timeout_s is not None
                else float(os.environ.get("REVIEW_TIMEOUT_S", "1200"))
            ),
        )
