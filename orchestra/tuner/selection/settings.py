"""Read the `[verify.test-impacted]` table and the scheduled workflow that uploads the map."""

from __future__ import annotations

from pathlib import PurePosixPath

from orchestra.canon.types import JsonValue
from orchestra.config.project_config import ProjectConfig

PLUGIN_ID = "test-impacted"
_TABLE = f"[verify.{PLUGIN_ID}]"


def _value(config: ProjectConfig, key: str) -> JsonValue:
    table = config.verify_config.get(PLUGIN_ID)
    if table is None or key not in table:
        raise ValueError(f"{_TABLE}.{key} is required")
    return table[key]


def _strings(value: JsonValue, key: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise ValueError(f"{_TABLE}.{key} must be a list of non-empty strings")
    return tuple(item for item in value if isinstance(item, str))


def always_patterns(config: ProjectConfig) -> tuple[str, ...]:
    """Return `always`, or no patterns when the key is absent."""
    table = config.verify_config.get(PLUGIN_ID, {})
    return _strings(table["always"], "always") if "always" in table else ()


def suite_wide_patterns(config: ProjectConfig) -> tuple[str, ...]:
    """Return `suite_wide`, or no patterns when the key is absent."""
    table = config.verify_config.get(PLUGIN_ID, {})
    return _strings(table["suite_wide"], "suite_wide") if "suite_wide" in table else ()


def base_branch(config: ProjectConfig) -> str:
    value = _value(config, "base")
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{_TABLE}.base must be a non-empty branch name")
    return value


def full_suite_checks(config: ProjectConfig) -> tuple[str, ...]:
    names = _strings(_value(config, "full_suite"), "full_suite")
    if not names:
        raise ValueError(f"{_TABLE}.full_suite must name at least one check")
    for name in names:
        check = config.checks.get(name)
        if check is None or check.command is None:
            raise ValueError(f"{_TABLE}.full_suite names {name}, which is not a command check")
    return names


def source_roots(config: ProjectConfig) -> tuple[str, ...]:
    """Return the directories whose files tests load at run time, such as package data."""
    roots = _strings(_value(config, "source_roots"), "source_roots")
    if not roots:
        raise ValueError(f"{_TABLE}.source_roots must name at least one directory")
    for root in roots:
        path = PurePosixPath(root)
        if path.is_absolute() or ".." in path.parts or path.as_posix() != root.rstrip("/"):
            raise ValueError(f"{_TABLE}.source_roots must hold relative directories, got {root!r}")
    return tuple(root.rstrip("/") for root in roots)


def max_map_age_days(config: ProjectConfig) -> int:
    value = _value(config, "max_map_age_days")
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{_TABLE}.max_map_age_days must be a positive whole number")
    return value


def pytest_batches(config: ProjectConfig) -> tuple[tuple[str, ...], ...]:
    """Return the pytest argument lists that `coverage-map build` runs, one per test tree."""
    value = _value(config, "batches")
    if not isinstance(value, list) or not value:
        raise ValueError(f"{_TABLE}.batches must be a list of pytest argument lists")
    return tuple(_strings(batch, "batches") for batch in value)


def schedule_workflow(config: ProjectConfig) -> str:
    """Return the file name of the workflow that uploads the map."""
    path = config.ci.workflows.get("schedule")
    if path is None:
        raise ValueError("[ci.workflows].schedule is required to fetch the coverage map")
    return PurePosixPath(path).name


def validate(config: ProjectConfig) -> None:
    always_patterns(config)
    suite_wide_patterns(config)
    base_branch(config)
    full_suite_checks(config)
    source_roots(config)
    max_map_age_days(config)
    pytest_batches(config)
