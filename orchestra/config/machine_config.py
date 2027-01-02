"""Global and repository-local machine settings."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from orchestra.config.agent_config import LOCAL_CONFIG_PATH, parse_toml
from orchestra.config.project_config import (
    ProjectConfigError,
    is_string_mapping,
    parse_queue_parallel,
    positive_int,
    string_list,
)
from orchestra.tools.errors import ToolError
from orchestra.tools.git import Git

GLOBAL_CONFIG_DIR = ".canon"
GLOBAL_CONFIG_NAME = "config.toml"
MACHINE_DELIVER_KEYS = ("job_timeout_s", "fix_retries", "poll_interval_s")
MACHINE_LAND_KEYS = ("merge_timeout_s",)
MACHINE_QUEUE_KEYS = ("shutdown_timeout_s", "parallel")
_GLOBAL_TABLES = frozenset({"deliver", "land", "queue", "agents"})
_LOCAL_TABLES = frozenset({"deliver", "land", "queue", "agents", "dashboard", "verification"})


def global_config_path() -> Path:
    """The machine-wide config path, evaluated from the current home directory."""
    return Path.home() / GLOBAL_CONFIG_DIR / GLOBAL_CONFIG_NAME


def local_config_path(primary: Path) -> Path:
    return primary / LOCAL_CONFIG_PATH


def read_global_config() -> tuple[Mapping[str, object], str | None]:
    """Load `~/.canon/config.toml`. A missing file contributes no layer."""
    path = global_config_path()
    if not path.exists() and not path.is_symlink():
        return {}, None
    table = _read_toml(path)
    validate_machine_table(table, path, local=False)
    return table, str(path)


def read_local_config(primary: Path) -> tuple[Mapping[str, object], str | None]:
    """Load the primary checkout's untracked `orchestra.local.toml`."""
    path = local_config_path(primary)
    if not path.exists() and not path.is_symlink():
        return {}, None
    try:
        tracked = Git(primary).text("ls-files", "--", LOCAL_CONFIG_PATH)
    except ToolError as exc:
        raise ProjectConfigError(f"cannot tell whether git tracks {path}: {exc}") from exc
    if tracked:
        raise ProjectConfigError(f"git tracks {path}; {LOCAL_CONFIG_PATH} must stay untracked")
    table = _read_toml(path)
    validate_machine_table(table, path, local=True)
    return table, str(path)


def validate_machine_table(table: Mapping[str, object], path: Path, *, local: bool) -> None:
    allowed = _LOCAL_TABLES if local else _GLOBAL_TABLES
    errors: list[str] = []
    for key, value in table.items():
        if key not in allowed:
            if not local and key == "dashboard":
                errors.extend(_global_dashboard_errors(value))
            else:
                errors.append(f"{key} is not allowed")
        elif key == "deliver":
            errors.extend(_field_errors(value, "deliver", MACHINE_DELIVER_KEYS))
        elif key == "land":
            errors.extend(_field_errors(value, "land", MACHINE_LAND_KEYS))
        elif key == "queue":
            errors.extend(_field_errors(value, "queue", MACHINE_QUEUE_KEYS))
        elif key == "agents":
            if not is_string_mapping(value):
                errors.append("agents must be a TOML table")
        elif key == "dashboard":
            errors.extend(_local_dashboard_errors(value))
        elif key == "verification":
            errors.extend(_local_verification_errors(value))
    if errors:
        raise ProjectConfigError(f"{path}: {'; '.join(errors)}")


def _local_verification_errors(value: object) -> list[str]:
    if not is_string_mapping(value):
        return ["verification must be a TOML table"]
    return [
        f"verification.{key} is not allowed in {LOCAL_CONFIG_PATH}; "
        "use verification.runners or verification.routing"
        for key in value
        if key not in ("runners", "routing")
    ]


def _global_dashboard_errors(value: object) -> list[str]:
    if not is_string_mapping(value) or not value:
        return ["dashboard.merge_users is not allowed"]
    if "merge_users" in value:
        errors = ["dashboard.merge_users is not allowed"]
        errors.extend(f"dashboard.{key} is not allowed" for key in value if key != "merge_users")
        return errors
    return [f"dashboard.{key} is not allowed" for key in value]


def _local_dashboard_errors(value: object) -> list[str]:
    if not is_string_mapping(value):
        return ["dashboard must be a TOML table"]
    errors = [f"dashboard.{key} is not allowed" for key in value if key != "merge_users"]
    if "merge_users" in value:
        try:
            string_list(value.get("merge_users"), "dashboard.merge_users")
        except ProjectConfigError as exc:
            errors.append(str(exc))
    return errors


def _field_errors(value: object, table: str, allowed: tuple[str, ...]) -> list[str]:
    if not is_string_mapping(value):
        return [f"{table} must be a TOML table"]
    errors: list[str] = []
    for key, item in value.items():
        dotted = f"{table}.{key}"
        if key not in allowed:
            errors.append(f"{dotted} is not allowed")
            continue
        try:
            _validate_machine_value(item, dotted, dotted)
        except ProjectConfigError as exc:
            errors.append(str(exc))
    return errors


def _validate_machine_value(value: object, label: str, dotted: str) -> None:
    if dotted == "deliver.fix_retries":
        if type(value) is not int or value < 0:
            raise ProjectConfigError(f"{label} must be a non-negative integer")
        return
    if dotted == "queue.parallel":
        parse_queue_parallel(value, label)
        return
    positive_int(value, label)


def _read_toml(path: Path) -> Mapping[str, object]:
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ProjectConfigError(f"cannot decode project config: {path}") from exc
    except OSError as exc:
        raise ProjectConfigError(f"cannot read project config: {path}") from exc
    return parse_toml(text, str(path))


def machine_value(table: Mapping[str, object], key: str) -> object | None:
    name, field = key.split(".", 1)
    section = table.get(name)
    if is_string_mapping(section) and field in section:
        return section[field]
    return None
