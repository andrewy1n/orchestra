"""Shared helpers for the meta-verifiers that run tests or parse changed source."""

from __future__ import annotations

import ast
from collections.abc import Sequence
from pathlib import Path, PurePosixPath

from orchestra.config.project_config import ProjectConfig

META_TABLE = "meta"


def meta_runner(config: ProjectConfig) -> tuple[str, ...]:
    """Return ``[verify.meta].runner`` when set, else ``[verify.unit].runner``."""
    value = config.verify_config.get(META_TABLE, {}).get("runner")
    if value is None:
        return tuple(config.runner)
    if not isinstance(value, list) or not value:
        raise ValueError("[verify.meta].runner must be a non-empty argv list")
    argv = [item for item in value if isinstance(item, str)]
    if len(argv) != len(value):
        raise ValueError("[verify.meta].runner must contain only strings")
    if argv.count("{tests}") != 1 or not any("{report}" in item for item in argv):
        raise ValueError("[verify.meta].runner must include {tests} once and {report}")
    return tuple(argv)


def conftest_groups(root: Path, targets: Sequence[str]) -> list[tuple[str, ...]]:
    """Split test files that would import each other's `conftest` module in one process."""
    groups: dict[str, list[str]] = {}
    for target in targets:
        groups.setdefault(_conftest_home(root, target), []).append(target)
    return [tuple(files) for _, files in sorted(groups.items())]


def _conftest_home(root: Path, target: str) -> str:
    for directory in PurePosixPath(target).parents:
        folder = root / directory
        if (folder / "conftest.py").is_file() and not (folder / "__init__.py").is_file():
            return directory.as_posix()
    return ""


def parse_source(source: str | bytes) -> ast.Module | None:
    """Parse arbitrary user code, or return ``None`` when it is not valid Python."""
    try:
        return ast.parse(source)
    # nosemgrep: orchestra.fail-loud-except -- None marks user code that is not valid Python
    except SyntaxError:
        return None
