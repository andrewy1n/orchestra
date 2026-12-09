"""Shared helpers for the meta-verifiers that run tests or parse changed source."""

from __future__ import annotations

import ast

from orchestra.canon.project_config import ProjectConfig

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


def parse_source(source: str | bytes) -> ast.Module | None:
    """Parse arbitrary user code, or return ``None`` when it is not valid Python."""
    try:
        return ast.parse(source)
    except SyntaxError:
        return None
