"""Tell test files from source files, limited to the project's pytest test roots."""

from __future__ import annotations

import fnmatch
import re
from collections.abc import Sequence
from pathlib import Path, PurePosixPath

from orchestra.tools import Git
from orchestra.tuner.meta.policy import pytest_testpaths

DEFAULT_ROOTS = ("tests",)
_TESTPATHS = re.compile(r"^\s*testpaths\s*=\s*(.+)$", re.M)


def test_roots(root: Path, revision: str) -> tuple[str, ...]:
    """Return the pytest ``testpaths`` at ``revision``, or ``tests`` when none is set."""
    git = Git(root)
    ini = git.show_bytes(revision, "pytest.ini")
    if ini is not None:
        match = _TESTPATHS.search(ini.decode("utf-8", errors="replace"))
        if match is not None:
            return _normalize(match.group(1).split()) or DEFAULT_ROOTS
    project = git.show_bytes(revision, "pyproject.toml")
    if project is not None:
        paths = pytest_testpaths(project.decode("utf-8", errors="replace"))
        return _normalize(paths) or DEFAULT_ROOTS
    return DEFAULT_ROOTS


def is_test_path(path: str, roots: Sequence[str]) -> bool:
    """Return whether ``path`` is a Python file under a test root."""
    pure = PurePosixPath(path)
    return pure.suffix == ".py" and any(_under(pure, root) for root in roots)


def is_test_module(path: str, roots: Sequence[str]) -> bool:
    """Return whether pytest collects ``path``: a ``test_*.py`` or ``*_test.py`` under a test root."""
    name = PurePosixPath(path).name
    return is_test_path(path, roots) and (name.startswith("test_") or name.endswith("_test.py"))


def _under(pure: PurePosixPath, root: str) -> bool:
    if any(mark in root for mark in "*?["):
        return fnmatch.fnmatch(pure.as_posix(), root) or fnmatch.fnmatch(
            pure.as_posix(), root.rstrip("/") + "/*"
        )
    base = PurePosixPath(root)
    return pure == base or base in pure.parents


def _normalize(items: Sequence[str]) -> tuple[str, ...]:
    cleaned = (item.strip().strip("/") for item in items)
    return tuple(item.removeprefix("./") for item in cleaned if item and item != ".")
