"""Name the runner fault that a CLI message reports."""

from __future__ import annotations

import re

from orchestra.conductor.agents.types import ErrorKind

_CLAUDE_PLAN_LIMIT = (
    r"you['\u2019]ve (?:hit|reached) your "
    r"(?:(?:5-hour|session|weekly|opus|sonnet|fable|fast|(?:channel['\u2019]s )?monthly spend) )?"
    r"limit\b(?! of\b)"
    r"|you['\u2019]re out of usage credits"
)

_NAMED: tuple[tuple[ErrorKind, re.Pattern[str]], ...] = (
    (
        "rate_limit",
        re.compile(
            rf"rate[ _-]?limit|usage[ _-]?limit|quota|overload|\b429\b|{_CLAUDE_PLAN_LIMIT}",
            re.IGNORECASE,
        ),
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
