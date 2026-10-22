"""Stable keyset identities for manifests that claim corpus completeness."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Iterable

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def keyset_identity(keys: Iterable[tuple[str, int]]) -> dict[str, int | str]:
    """Return a deterministic count and digest for unique PR keys."""
    normalized = []
    for repo, number in keys:
        if (
            not isinstance(repo, str)
            or not repo.strip()
            or repo != repo.strip()
            or isinstance(number, bool)
            or not isinstance(number, int)
            or number <= 0
        ):
            raise ValueError("manifest identity requires valid (repo, PR number) keys")
        normalized.append((repo, number))
    if not normalized or len(normalized) != len(set(normalized)):
        raise ValueError("manifest identity requires a non-empty unique keyset")
    canonical = "".join(f"{repo}\t{number}\n" for repo, number in sorted(normalized))
    return {
        "key_count": len(normalized),
        "keyset_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
    }


def load_corpus_identity(path: str | Path) -> dict[str, object]:
    """Read and validate a version-controlled expected corpus identity."""
    identity = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(identity, dict):
        raise ValueError("corpus identity must be a JSON object")
    name = identity.get("name")
    key_count = identity.get("key_count")
    digest = identity.get("keyset_sha256")
    if (
        not isinstance(name, str)
        or not name.strip()
        or isinstance(key_count, bool)
        or not isinstance(key_count, int)
        or key_count <= 0
        or not isinstance(digest, str)
        or not _SHA256_RE.fullmatch(digest)
    ):
        raise ValueError("corpus identity requires name, positive key_count, and SHA-256 keyset")
    source = identity.get("source")
    if source is not None and (not isinstance(source, str) or not source.strip()):
        raise ValueError("corpus identity source must be a non-empty string when present")
    return identity


def validate_corpus_identity(
    keys: Iterable[tuple[str, int]], identity_path: str | Path
) -> dict[str, object]:
    """Fail closed unless keys equal the independently pinned corpus keyset."""
    expected = load_corpus_identity(identity_path)
    actual = keyset_identity(keys)
    if (
        actual["key_count"] != expected["key_count"]
        or actual["keyset_sha256"] != expected["keyset_sha256"]
    ):
        raise ValueError(
            "manifest identity does not match approved corpus "
            f"{expected['name']!r}: expected {expected['key_count']} keys/"
            f"{expected['keyset_sha256']}, got {actual['key_count']} keys/"
            f"{actual['keyset_sha256']}"
        )
    return expected
