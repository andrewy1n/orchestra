"""Host-local authorization settings for dashboard write actions."""

from pathlib import Path

from orchestra.config.agent_config import read_local_config
from orchestra.config.project_config import ProjectConfigError, string_list, toml_table


def merge_users(primary: Path) -> tuple[str, ...]:
    dashboard = toml_table(read_local_config(primary).get("dashboard", {}), "dashboard")
    if unknown := dashboard.keys() - {"merge_users"}:
        raise ProjectConfigError(f"unknown dashboard settings: {', '.join(sorted(unknown))}")
    return string_list(dashboard.get("merge_users", []), "dashboard.merge_users")
