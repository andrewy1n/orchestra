"""Canonical addresses for immutable file content."""

from __future__ import annotations

import hashlib
import re

from orchestra.canon.errors import StoreError

CONTENT_TYPE = "content"
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")


def is_content_digest(value: object) -> bool:
    return isinstance(value, str) and _DIGEST.fullmatch(value) is not None


def content_digest(data: bytes) -> str:
    return f"sha256:{hashlib.sha256(data).hexdigest()}"


def verify_content(digest: str, data: object) -> bytes:
    if not isinstance(data, bytes) or content_digest(data) != digest:
        raise StoreError(f"content digest mismatch for {digest}")
    return data
