"""Resolve project and agent settings from one worktree or Git revision."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Literal

from orchestra.config.agent_config import (
    LOCAL_CONFIG_PATH,
    AgentSettings,
    agent_settings_from_table,
    merged_agent_table,
    parse_toml,
    read_local_config,
)
from orchestra.config.project_config import (
    CONFIG_PATH,
    DeliverSettings,
    ProjectConfig,
    ProjectConfigError,
    is_string_mapping,
    parse_project_config,
    toml_table,
)
from orchestra.tools.errors import ToolError, ToolNotFoundError
from orchestra.tools.git import Git

Layer = Literal["project", "local", "default"]
_INHERITED_WAITS = ("land.merge_timeout_s", "queue.shutdown_timeout_s")


@dataclass(frozen=True)
class SettingOrigin:
    layer: Layer
    file: str | None
    commit: str | None
    key: str


@dataclass(frozen=True)
class ResolvedSettings:
    project: ProjectConfig
    agents: AgentSettings
    origins: Mapping[str, SettingOrigin]
    agents_table: Mapping[str, object] | None
    source_file: str
    commit: str | None

    @property
    def deliver(self) -> DeliverSettings:
        return self.project.deliver

    @property
    def merge_timeout_s(self) -> int:
        return self.project.merge_timeout_s

    @property
    def shutdown_timeout_s(self) -> int:
        return self.project.shutdown_timeout_s


def resolve_worktree(worktree: Path, primary: Path) -> ResolvedSettings:
    """Resolve settings from a worktree and its primary checkout."""
    path = worktree / CONFIG_PATH
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ProjectConfigError(f"required project config is missing: {path}") from exc
    except UnicodeDecodeError as exc:
        raise ProjectConfigError(f"cannot decode project config: {path}") from exc
    except OSError as exc:
        raise ProjectConfigError(f"cannot read project config: {path}") from exc
    tracked = parse_toml(text, str(path))
    project = parse_project_config(text, source=str(path))
    local = read_local_config(primary)
    return _resolved(
        project,
        tracked,
        local,
        source_file=str(path),
        commit=None,
        local_file=str(primary / LOCAL_CONFIG_PATH),
    )


def resolve_revision(primary: Path, revision: str) -> ResolvedSettings:
    """Resolve tracked settings from one commit and the primary local file."""
    try:
        git = Git(primary)
        commit = git.resolve(revision)
        if commit is None:
            raise ProjectConfigError(f"cannot resolve commit {revision}")
        config_result = git.run("show", f"{commit}:{CONFIG_PATH}")
        if config_result.returncode != 0:
            raise ProjectConfigError(f"cannot load {CONFIG_PATH} at commit {revision}")
    except ToolNotFoundError as exc:
        raise ProjectConfigError("git executable not found while loading project config") from exc
    except ToolError as exc:
        raise ProjectConfigError(exc.stderr.strip() or str(exc)) from exc
    except UnicodeDecodeError as exc:
        raise ProjectConfigError(f"cannot decode {CONFIG_PATH} at {revision}: {exc}") from exc
    text = config_result.stdout
    project = parse_project_config(text, source=f"{CONFIG_PATH} at {commit}")
    tracked = parse_toml(text, f"{CONFIG_PATH} at {commit}")
    local = read_local_config(primary)
    return _resolved(
        project,
        tracked,
        local,
        source_file=CONFIG_PATH,
        commit=commit,
        local_file=str(primary / LOCAL_CONFIG_PATH),
    )


def _resolved(
    project: ProjectConfig,
    tracked: Mapping[str, object],
    local: Mapping[str, object],
    *,
    source_file: str,
    commit: str | None,
    local_file: str,
) -> ResolvedSettings:
    agents = agent_settings_from_table(project.deliver, merged_agent_table(tracked, local))
    table = merged_agent_table(tracked, local)
    origins = _origins(
        project,
        tracked,
        local,
        agents,
        table,
        source_file=source_file,
        commit=commit,
        local_file=local_file,
    )
    return ResolvedSettings(project, agents, MappingProxyType(origins), table, source_file, commit)


def _origins(
    project: ProjectConfig,
    tracked: Mapping[str, object],
    local: Mapping[str, object],
    agents: AgentSettings,
    table: Mapping[str, object] | None,
    *,
    source_file: str,
    commit: str | None,
    local_file: str,
) -> dict[str, SettingOrigin]:
    origins: dict[str, SettingOrigin] = {}
    for key in (
        "deliver.adapter",
        "deliver.model",
        "deliver.job_timeout_s",
        "deliver.fix_retries",
        "deliver.poll_interval_s",
        "land.merge_timeout_s",
        "queue.shutdown_timeout_s",
    ):
        origins[key] = _project_origin(tracked, key, source_file, commit)
    job = origins["deliver.job_timeout_s"]
    for key in _INHERITED_WAITS:
        if origins[key].layer == "default":
            origins[key] = SettingOrigin(job.layer, job.file, job.commit, "deliver.job_timeout_s")
    if table is None:
        origins.update(_single_runner_origins(origins, agents))
        return origins
    tracked_agents = tracked.get("agents")
    local_agents = local.get("agents")
    tracked_table: Mapping[str, object] = (
        toml_table(tracked_agents, "agents") if tracked_agents is not None else {}
    )
    local_table: Mapping[str, object] = (
        toml_table(local_agents, "agents") if local_agents is not None else {}
    )
    for leaf in _agent_setting_leaves(agents):
        origins[leaf] = _leaf_origin(
            leaf,
            tracked_table,
            local_table,
            source_file=source_file,
            commit=commit,
            local_file=local_file,
        )
    return origins


def _project_origin(
    tracked: Mapping[str, object], key: str, source_file: str, commit: str | None
) -> SettingOrigin:
    table_name, field = key.split(".", 1)
    table = tracked.get(table_name)
    if is_string_mapping(table) and field in table:
        return SettingOrigin("project", source_file, commit, key)
    return SettingOrigin("default", None, None, key)


def _leaf_origin(
    leaf: str,
    tracked: Mapping[str, object],
    local: Mapping[str, object],
    *,
    source_file: str,
    commit: str | None,
    local_file: str,
) -> SettingOrigin:
    path = leaf.split(".")[1:]
    if _has_path(local, path):
        return SettingOrigin("local", local_file, None, leaf)
    if _has_path(tracked, path):
        return SettingOrigin("project", source_file, commit, leaf)
    return SettingOrigin("default", None, None, leaf)


def _single_runner_origins(
    origins: Mapping[str, SettingOrigin],
    agents: AgentSettings,
) -> dict[str, SettingOrigin]:
    found: dict[str, SettingOrigin] = {}
    adapter = origins["deliver.adapter"]
    model = origins["deliver.model"]
    for name, runner in agents.runners.items():
        found[f"agents.runners.{name}.adapter"] = SettingOrigin(
            adapter.layer, adapter.file, adapter.commit, "deliver.adapter"
        )
        if runner.model is None:
            found[f"agents.runners.{name}.model"] = SettingOrigin(
                "default", None, None, f"agents.runners.{name}.model"
            )
        else:
            found[f"agents.runners.{name}.model"] = SettingOrigin(
                model.layer, model.file, model.commit, "deliver.model"
            )
    for leaf in _agent_setting_leaves(agents):
        if leaf not in found:
            found[leaf] = SettingOrigin("default", None, None, leaf)
    return found


def _agent_setting_leaves(agents: AgentSettings) -> tuple[str, ...]:
    leaves: list[str] = []
    for name, runner in agents.runners.items():
        prefix = f"agents.runners.{name}"
        leaves.extend(
            (
                f"{prefix}.adapter",
                f"{prefix}.model",
                f"{prefix}.tags",
                f"{prefix}.context",
                f"{prefix}.weight",
            )
        )
        if runner.quota is None:
            leaves.append(f"{prefix}.quota")
        else:
            leaves.append(f"{prefix}.quota.window")
            leaves.append(f"{prefix}.quota.max_jobs")
    leaves.append("agents.tier_order")
    for name in agents.tiers:
        leaves.append(f"agents.tiers.{name}.pool")
        leaves.append(f"agents.tiers.{name}.policy")
    for size in agents.sizes:
        leaves.append(f"agents.sizes.{size}")
    for role in agents.roles:
        leaves.append(f"agents.roles.{role}")
    for name in agents.profiles:
        leaves.append(f"agents.profiles.{name}.pool")
        leaves.append(f"agents.profiles.{name}.min_context")
    leaves.extend(
        (
            "agents.quota_wait_max_s",
            "agents.pause_after_faults",
            "agents.cooldown_s",
        )
    )
    return tuple(leaves)


def _has_path(table: Mapping[str, object], path: list[str]) -> bool:
    current: object = table
    for index, part in enumerate(path):
        if not is_string_mapping(current) or part not in current:
            return False
        current = current[part]
        if index < len(path) - 1 and not is_string_mapping(current):
            return False
    return True
