"""Recognize dashboard frontend paths and TypeScript tests the meta-verifiers cannot audit."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import PurePosixPath

from orchestra.tuner.meta.diff import ChangedFile

FRONTEND_ROOT = "dashboard/frontend"
UNSUPPORTED_SURFACE = "not supported for this surface"

_VITEST_SUFFIXES = (".test.ts", ".test.tsx")
_PLAYWRIGHT_SUFFIX = ".spec.ts"


def is_frontend_path(path: str) -> bool:
    """Return whether ``path`` sits under ``dashboard/frontend``."""
    return path == FRONTEND_ROOT or path.startswith(f"{FRONTEND_ROOT}/")


def is_frontend_test(path: str) -> bool:
    """Return whether ``path`` is a Vitest or Playwright test in the dashboard frontend."""
    if not is_frontend_path(path):
        return False
    pure = PurePosixPath(path)
    name = pure.name
    if name.endswith(_VITEST_SUFFIXES):
        return True
    return len(pure.parts) >= 3 and pure.parts[2] == "e2e" and name.endswith(_PLAYWRIGHT_SUFFIX)


def has_frontend_change(changes: Sequence[ChangedFile]) -> bool:
    """Return whether ``base..head`` touches the dashboard frontend."""
    return any(is_frontend_path(item.path) for item in changes)
