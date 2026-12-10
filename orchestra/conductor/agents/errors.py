"""Name the runner fault that a CLI message reports."""

from __future__ import annotations

import re

from orchestra.conductor.agents.types import ErrorKind

_NAMED: tuple[tuple[ErrorKind, re.Pattern[str]], ...] = (
    (
        "rate_limit",
        re.compile(r"rate[ _-]?limit|usage[ _-]?limit|quota|overload|\b429\b", re.IGNORECASE),
    ),
    (
        "auth",
        re.compile(
            r"authenticat|\blog(?:ged)?[ _-]?in\b|api[ _-]?key|\b401\b",
            re.IGNORECASE,
        ),
    ),
)


def classify(message: str, otherwise: ErrorKind) -> ErrorKind:
    for kind, pattern in _NAMED:
        if pattern.search(message):
            return kind
    return otherwise
