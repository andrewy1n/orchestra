from __future__ import annotations

import re
import shlex
from collections.abc import Sequence
from functools import lru_cache

FILES_PLACEHOLDER = "{files}"
EXCLUDE_PREFIX = ":!"


@lru_cache(maxsize=256)
def _compile(pattern: str) -> re.Pattern[str]:
    out: list[str] = []
    i = 0
    n = len(pattern)
    while i < n:
        c = pattern[i]
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif c == "*":
            out.append("[^/]*")
            i += 1
        elif c == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(c))
            i += 1
    return re.compile("".join(out) + r"\Z", re.DOTALL)


def _matches(pattern: str, path: str) -> bool:
    return _compile(pattern).match(path) is not None


def normalize_scope(scope: Sequence[str]) -> list[str]:
    out: list[str] = []
    for item in scope:
        if any(char in item for char in "*?"):
            out.append(item)
            continue
        plain = item.rstrip("/")
        out.extend([plain, f"{plain}/**"])
    return out


def paths_in_scope(scope: Sequence[str], paths: Sequence[str]) -> list[str]:
    scope = normalize_scope(scope)
    if not scope:
        return list(paths)
    includes = [s for s in scope if not s.startswith(EXCLUDE_PREFIX)]
    excludes = [s[len(EXCLUDE_PREFIX) :] for s in scope if s.startswith(EXCLUDE_PREFIX)]
    kept: list[str] = []
    for path in paths:
        if includes and not any(_matches(p, path) for p in includes):
            continue
        if any(_matches(p, path) for p in excludes):
            continue
        kept.append(path)
    return kept


def expand_files(command: str, paths: Sequence[str]) -> str:
    if FILES_PLACEHOLDER not in command:
        return command
    return command.replace(FILES_PLACEHOLDER, shlex.join(paths))
