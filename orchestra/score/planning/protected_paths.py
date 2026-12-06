"""Decide whether a declared path is too broad to approve."""

from __future__ import annotations

_WILDCARDS = "*?"


def is_broad(declaration: str) -> bool:
    segments = declaration.split("/")
    if any(char in segments[0] for char in _WILDCARDS):
        return True
    if len(segments) == 1:
        return False
    if len(segments) == 2:
        return segments[1] in {"*", "**"}
    return "**" in segments[:-1] or any(char in segments[1] for char in _WILDCARDS)
