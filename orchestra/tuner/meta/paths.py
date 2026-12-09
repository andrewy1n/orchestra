"""Glob matching for repo-relative paths, with the semantics of `[verification.trust_surface].paths`."""

from __future__ import annotations

import re
from collections.abc import Sequence


def glob_regex(glob: str) -> re.Pattern[str]:
    parts: list[str] = []
    index = 0
    while index < len(glob):
        if glob.startswith("**/", index):
            parts.append("(?:.*/)?")
            index += 3
        elif glob.startswith("**", index):
            parts.append(".*")
            index += 2
        elif glob[index] == "*":
            parts.append("[^/]*")
            index += 1
        elif glob[index] == "?":
            parts.append("[^/]")
            index += 1
        else:
            parts.append(re.escape(glob[index]))
            index += 1
    return re.compile("".join(parts))


def matches_any(path: str, patterns: Sequence[str]) -> bool:
    return any(glob_regex(pattern).fullmatch(path) for pattern in patterns)
