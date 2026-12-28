"""Tell test files from source files, limited to the project's pytest test roots."""

from __future__ import annotations

import configparser
import fnmatch
import re
from collections.abc import Sequence
from pathlib import Path, PurePosixPath

from orchestra.tools import Git
from orchestra.tuner.meta.policy import pytest_ini_option

DEFAULT_ROOTS = ("tests",)
_SECTION_HEADER = re.compile(r"^\s*\[", re.M)
_FALLBACK_INIS = (("tox.ini", "pytest"), ("setup.cfg", "tool:pytest"))


def test_roots(root: Path, revision: str) -> tuple[str, ...]:
    """Return the pytest ``testpaths`` at ``revision``, or ``tests`` when none is set.

    The first configuration file pytest would use wins: ``pytest.ini``, then
    ``pyproject.toml``, ``tox.ini`` and ``setup.cfg``. A ``.`` root is dropped.
    """
    return _normalize(_pytest_option(root, revision, "testpaths")) or DEFAULT_ROOTS


def no_recurse_dirs(root: Path, revision: str) -> tuple[str, ...]:
    """Read configured pytest directory globs at the selected revision."""
    return tuple(_pytest_option(root, revision, "norecursedirs"))


def _pytest_option(root: Path, revision: str, option: str) -> list[str]:
    git = Git(root)
    values = _ini_option(git.show_bytes(revision, "pytest.ini"), "pytest", option, always=True)
    if values is not None:
        return values
    project = git.show_bytes(revision, "pyproject.toml")
    if project is not None:
        values = pytest_ini_option(project.decode("utf-8", errors="replace"), option)
        if values is not None:
            return values
    for name, section in _FALLBACK_INIS:
        values = _ini_option(git.show_bytes(revision, name), section, option, always=False)
        if values is not None:
            return values
    return []


def _ini_option(data: bytes | None, section: str, option: str, *, always: bool) -> list[str] | None:
    if data is None:
        return None
    parser = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=("#", ";"))
    text = data.decode("utf-8", errors="replace")
    if _SECTION_HEADER.search(text) is None:
        return [] if always else None
    parser.read_string(text, source=section)
    if not parser.has_section(section):
        return [] if always else None
    return parser.get(section, option, fallback="").split()


def is_test_path(path: str, roots: Sequence[str]) -> bool:
    """Return whether ``path`` is a Python file under a test root."""
    pure = PurePosixPath(path)
    return pure.suffix == ".py" and any(_under(pure, root) for root in roots)


def is_test_file(path: str, roots: Sequence[str]) -> bool:
    """Return whether ``path`` is any file under a test root: a module, a conftest or a fixture."""
    return any(_under(PurePosixPath(path), root) for root in roots)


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
