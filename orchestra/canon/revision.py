"""Canonical revision tokens for semantic records."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar

from orchestra.canon.types import Record

_stored_revisions: ContextVar[dict[str, str] | None] = ContextVar(
    "canon_stored_revisions", default=None
)


def canonical_body(record: Record | Mapping[str, object]) -> dict[str, object]:
    # An empty body is omitted so a bodyless record hashes identically before and
    # after the Markdown format migration.
    return {
        key: value
        for key, value in record.items()
        if key != "revision" and not (key == "body" and not value)
    }


def compute_revision(record: Record | Mapping[str, object]) -> str:
    canonical = json.dumps(canonical_body(record), sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode()).hexdigest()
    return f"sha256:{digest}"


def with_revision(record: Record) -> Record:
    out: Record = {**record}
    out["revision"] = compute_revision(out)
    return out


@contextmanager
def memoize_stored_revisions() -> Generator[None, None, None]:
    token = _stored_revisions.set({})
    try:
        yield
    finally:
        _stored_revisions.reset(token)


def stored_revision(raw: str, record: Record | Mapping[str, object]) -> str:
    memo = _stored_revisions.get()
    if memo is not None:
        cached = memo.get(raw)
        if cached is not None:
            return cached
    revision = compute_revision(record)
    if memo is not None:
        memo[raw] = revision
    return revision
