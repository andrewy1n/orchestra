"""Dashboard hash routes."""

from __future__ import annotations

from urllib.parse import quote


def hash_route(*parts: str) -> str:
    return "#/" + "/".join(quote(part, safe="") for part in parts)
