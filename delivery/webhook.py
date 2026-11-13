"""Authenticated intake for GitHub pull-request webhooks."""

from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
from collections.abc import Mapping

from engine.prompt import PROMPT_VERSION

from .store import DeliveryConflict, DeliveryStore

MAX_BODY_BYTES = 1_048_576
SUPPORTED_ACTIONS = {"opened", "reopened", "synchronize", "ready_for_review"}


def _response(status: int, value: str) -> tuple[int, dict[str, str]]:
    return status, {"status": value}


def handle_webhook(
    headers: Mapping[str, str],
    body: bytes,
    secret: str,
    store: DeliveryStore,
) -> tuple[int, dict[str, str]]:
    """Verify and durably queue one supported PR event.

    The signature covers the exact raw bytes. Parsing or trusting payload
    fields before the constant-time HMAC check would cross the webhook trust
    boundary.
    """
    if not isinstance(secret, str) or not secret:
        raise ValueError("GitHub webhook secret is required")
    if not isinstance(body, bytes):
        return _response(400, "invalid_body")
    if len(body) > MAX_BODY_BYTES:
        return _response(413, "body_too_large")

    normalized = {str(key).lower(): str(value) for key, value in headers.items()}
    signature = normalized.get("x-hub-signature-256", "")
    expected = (
        "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    )
    if not hmac.compare_digest(signature, expected):
        return _response(401, "invalid_signature")

    if normalized.get("x-github-event") != "pull_request":
        return _response(202, "ignored")
    delivery_id = normalized.get("x-github-delivery", "")
    if not delivery_id:
        return _response(400, "missing_delivery_id")

    try:
        payload = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return _response(400, "invalid_json")
    if not isinstance(payload, dict):
        return _response(400, "invalid_payload")

    action = payload.get("action")
    pr = payload.get("pull_request")
    installation = payload.get("installation")
    repository = payload.get("repository")
    if action not in SUPPORTED_ACTIONS or not isinstance(pr, dict):
        return _response(202, "ignored")
    if pr.get("draft") is True:
        return _response(202, "ignored")
    if not isinstance(installation, dict) or not isinstance(repository, dict):
        return _response(400, "invalid_payload")
    head = pr.get("head")
    if not isinstance(head, dict):
        return _response(400, "invalid_payload")
    repo_name = repository.get("full_name")
    number = pr.get("number")
    head_sha = head.get("sha")
    installation_id = installation.get("id")
    if (
        not isinstance(repo_name, str)
        or not isinstance(head_sha, str)
        or isinstance(number, bool)
        or not isinstance(number, int)
        or isinstance(installation_id, bool)
        or not isinstance(installation_id, int)
    ):
        return _response(400, "invalid_payload")

    try:
        result = store.enqueue_review(
            delivery_id=delivery_id,
            payload_sha256=hashlib.sha256(body).hexdigest(),
            repo=repo_name,
            number=number,
            head_sha=head_sha,
            installation_id=installation_id,
            prompt_version=PROMPT_VERSION,
            pass_mode="single",  # webhook deliveries default to single-pass
        )
    except DeliveryConflict:
        return _response(409, "delivery_conflict")
    except ValueError:
        return _response(400, "invalid_payload")
    except sqlite3.Error:
        # Do not acknowledge work that was not durably queued; GitHub retries.
        return _response(503, "queue_unavailable")

    if result.duplicate_delivery or not result.created:
        return _response(202, "duplicate")
    return _response(202, "queued")
