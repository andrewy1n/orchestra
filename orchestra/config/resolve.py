"""Resolve project and agent settings from one worktree or Git revision."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from types import MappingProxyType
from typing import Literal

from orchestra.config.agent_config import (
    AgentSettings,
    agent_settings_from_table,
    merged_agent_table,
    parse_toml,
)
from orchestra.config.machine_config import (
    machine_value,
    read_global_config,
    read_local_config,
)
from orchestra.config.project_config import (
    CONFIG_PATH,
    DeliverSettings,
    ProjectConfig,
    ProjectConfigError,
    is_string_mapping,
    parse_project_config,
    parse_queue_parallel,
    positive_int,
    toml_table,
)
from orchestra.tools.errors import ToolError, ToolNotFoundError
from orchestra.tools.git import Git

Layer = Literal["default", "project", "global", "local", "run"]
_OPERATIONAL_KEYS = (
    "deliver.job_timeout_s",
    "deliver.fix_retries",
    "deliver.poll_interval_s",
    "land.merge_timeout_s",
    "queue.shutdown_timeout_s",
    "queue.parallel",
)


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

    @property
    def queue_parallel(self) -> int:
        return self.project.queue_parallel


def resolve_worktree(
    worktree: Path, primary: Path, overrides: Mapping[str, object] | None = None
) -> ResolvedSettings:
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
    global_table, global_file = read_global_config()
    local, local_file = read_local_config(primary)
    return _resolved(
        project,
        tracked,
        global_table,
        local,
        source_file=str(path),
        commit=None,
        global_file=global_file,
        local_file=local_file or str(primary / "orchestra.local.toml"),
        overrides=overrides,
    )


def resolve_revision(
    primary: Path, revision: str, overrides: Mapping[str, object] | None = None
) -> ResolvedSettings:
    """Resolve tracked settings from one commit and the primary local file."""
    try:
        git = Git(primary)
        commit = git.resolve(revision)
        if commit is None:
            raise ProjectConfigError(f"cannot resolve commit {revision}")
        blob = git.show_bytes(commit, CONFIG_PATH)
        if blob is None:
            raise ProjectConfigError(f"cannot load {CONFIG_PATH} at commit {revision}")
        text = blob.decode("utf-8")
    except ToolNotFoundError as exc:
        raise ProjectConfigError("git executable not found while loading project config") from exc
    except ToolError as exc:
        raise ProjectConfigError(exc.stderr.strip() or str(exc)) from exc
    except UnicodeDecodeError as exc:
        raise ProjectConfigError(f"cannot decode {CONFIG_PATH} at {revision}: {exc}") from exc
    project = parse_project_config(text, source=f"{CONFIG_PATH} at {commit}")
    tracked = parse_toml(text, f"{CONFIG_PATH} at {commit}")
    global_table, global_file = read_global_config()
    local, local_file = read_local_config(primary)
    return _resolved(
        project,
        tracked,
        global_table,
        local,
        source_file=CONFIG_PATH,
        commit=commit,
        global_file=global_file,
        local_file=local_file or str(primary / "orchestra.local.toml"),
        overrides=overrides,
    )


def _resolved(
    project: ProjectConfig,
    tracked: Mapping[str, object],
    global_table: Mapping[str, object],
    local: Mapping[str, object],
    *,
    source_file: str,
    commit: str | None,
    global_file: str | None,
    local_file: str,
    overrides: Mapping[str, object] | None,
) -> ResolvedSettings:
    applied = _apply_operational(project, global_table, local, overrides)
    try:
        agents_table = merged_agent_table(tracked, local, global_table)
        agents = agent_settings_from_table(applied.deliver, agents_table)
    except ProjectConfigError as exc:
        raise _agent_error(
            exc,
            tracked=tracked,
            global_table=global_table,
            local=local,
            source_file=source_file,
            global_file=global_file,
            local_file=local_file,
        ) from exc
    origins = _origins(
        tracked,
        global_table,
        local,
        agents,
        agents_table,
        source_file=source_file,
        commit=commit,
        global_file=global_file,
        local_file=local_file,
        overrides=overrides or {},
    )
    return ResolvedSettings(
        applied, agents, MappingProxyType(origins), agents_table, source_file, commit
    )


_AGENT_PATH = re.compile(r"agents(?:\.[A-Za-z0-9_-]+)*")
_UNKNOWN_AGENT_KEY = re.compile(
    r"^(agents(?:\.[A-Za-z0-9_-]+)*) has an unknown key: ([A-Za-z0-9_-]+)"
)


def _agent_error(
    error: ProjectConfigError,
    *,
    tracked: Mapping[str, object],
    global_table: Mapping[str, object],
    local: Mapping[str, object],
    source_file: str,
    global_file: str | None,
    local_file: str,
) -> ProjectConfigError:
    message = str(error)
    layers: list[tuple[str, Mapping[str, object]]] = []
    for table, display in (
        (tracked, source_file),
        (global_table, global_file),
        (local, local_file),
    ):
        agents = table.get("agents")
        if is_string_mapping(agents) and display:
            layers.append((display, agents))
    if not layers:
        return ProjectConfigError(f"{source_file}: {message}")
    path = _agent_error_path(message)
    if path is None:
        return ProjectConfigError(f"{source_file}: {message}")
    parts = path.split(".")[1:]
    scored = [(1 + _mapping_depth(agents, parts), display) for display, agents in layers]
    best = max(score for score, _ in scored)
    files = [display for score, display in scored if score == best]
    return ProjectConfigError(f"{', '.join(files)}: {message}")


def _agent_error_path(message: str) -> str | None:
    unknown = _UNKNOWN_AGENT_KEY.match(message)
    if unknown is not None:
        return f"{unknown.group(1)}.{unknown.group(2)}"
    found = _AGENT_PATH.match(message)
    return found.group(0) if found is not None else None


def _mapping_depth(table: Mapping[str, object], parts: list[str]) -> int:
    current: object = table
    depth = 0
    for part in parts:
        if not is_string_mapping(current) or part not in current:
            break
        current = current[part]
        depth += 1
    return depth


def _apply_operational(
    project: ProjectConfig,
    global_table: Mapping[str, object],
    local: Mapping[str, object],
    overrides: Mapping[str, object] | None,
) -> ProjectConfig:
    job = project.deliver.job_timeout_s
    retries = project.deliver.fix_retries
    poll = project.deliver.poll_interval_s
    merge = project.merge_timeout_s
    shutdown = project.shutdown_timeout_s
    parallel = project.queue_parallel
    for table in (global_table, local):
        job = _overlay_int(table, "deliver.job_timeout_s", job)
        retries = _overlay_retries(table, retries)
        poll = _overlay_int(table, "deliver.poll_interval_s", poll)
        merge = _overlay_int(table, "land.merge_timeout_s", merge)
        shutdown = _overlay_int(table, "queue.shutdown_timeout_s", shutdown)
        parallel = _overlay_parallel(table, parallel)
    if overrides:
        job, retries, poll, merge, shutdown, parallel = _apply_overrides(
            overrides, job, retries, poll, merge, shutdown, parallel
        )
    deliver = replace(project.deliver, job_timeout_s=job, fix_retries=retries, poll_interval_s=poll)
    return replace(
        project,
        deliver=deliver,
        merge_timeout_s=merge,
        shutdown_timeout_s=shutdown,
        queue_parallel=parallel,
    )


def _overlay_int(table: Mapping[str, object], key: str, current: int) -> int:
    value = machine_value(table, key)
    if value is None:
        return current
    return positive_int(value, key)


def _overlay_retries(table: Mapping[str, object], current: int) -> int:
    value = machine_value(table, "deliver.fix_retries")
    if value is None:
        return current
    if type(value) is not int or value < 0:
        raise ProjectConfigError("deliver.fix_retries must be a non-negative integer")
    return value


def _overlay_parallel(table: Mapping[str, object], current: int) -> int:
    value = machine_value(table, "queue.parallel")
    if value is None:
        return current
    return parse_queue_parallel(value)


def _apply_overrides(
    overrides: Mapping[str, object],
    job: int,
    retries: int,
    poll: int,
    merge: int,
    shutdown: int,
    parallel: int,
) -> tuple[int, int, int, int, int, int]:
    unknown = [key for key in overrides if key not in _OPERATIONAL_KEYS]
    if unknown:
        raise ProjectConfigError(f"unknown run override: {unknown[0]}")
    if "deliver.job_timeout_s" in overrides:
        job = positive_int(overrides["deliver.job_timeout_s"], "deliver.job_timeout_s")
    if "deliver.fix_retries" in overrides:
        value = overrides["deliver.fix_retries"]
        if type(value) is not int or value < 0:
            raise ProjectConfigError("deliver.fix_retries must be a non-negative integer")
        retries = value
    if "deliver.poll_interval_s" in overrides:
        poll = positive_int(overrides["deliver.poll_interval_s"], "deliver.poll_interval_s")
    if "land.merge_timeout_s" in overrides:
        merge = positive_int(overrides["land.merge_timeout_s"], "land.merge_timeout_s")
    if "queue.shutdown_timeout_s" in overrides:
        shutdown = positive_int(overrides["queue.shutdown_timeout_s"], "queue.shutdown_timeout_s")
    if "queue.parallel" in overrides:
        parallel = parse_queue_parallel(overrides["queue.parallel"])
    return job, retries, poll, merge, shutdown, parallel


def _origins(
    tracked: Mapping[str, object],
    global_table: Mapping[str, object],
    local: Mapping[str, object],
    agents: AgentSettings,
    table: Mapping[str, object] | None,
    *,
    source_file: str,
    commit: str | None,
    global_file: str | None,
    local_file: str,
    overrides: Mapping[str, object],
) -> dict[str, SettingOrigin]:
    origins: dict[str, SettingOrigin] = {}
    for key in (
        "deliver.adapter",
        "deliver.model",
        "deliver.job_timeout_s",
        "deliver.fix_retries",
        "deliver.poll_interval_s",
        "deliver.sandbox",
        "deliver.sandbox_writable_paths",
        "deliver.worktree_setup",
        "deliver.builder_checks",
        "land.adapter",
        "land.merge",
        "land.ui",
        "land.milestone",
        "land.config",
        "queue.parallel",
    ):
        origins[key] = _winning_origin(
            key,
            tracked,
            global_table,
            local,
            source_file=source_file,
            commit=commit,
            global_file=global_file,
            local_file=local_file,
            overrides=overrides,
        )
    origins["land.merge_timeout_s"] = _wait_origin(
        "land.merge_timeout_s",
        tracked,
        global_table,
        local,
        source_file=source_file,
        commit=commit,
        global_file=global_file,
        local_file=local_file,
        overrides=overrides,
    )
    origins["queue.shutdown_timeout_s"] = _wait_origin(
        "queue.shutdown_timeout_s",
        tracked,
        global_table,
        local,
        source_file=source_file,
        commit=commit,
        global_file=global_file,
        local_file=local_file,
        overrides=overrides,
    )
    if table is None:
        origins.update(_single_runner_origins(origins, agents))
        return origins
    tracked_agents = tracked.get("agents")
    global_agents = global_table.get("agents")
    local_agents = local.get("agents")
    tracked_table: Mapping[str, object] = (
        toml_table(tracked_agents, "agents") if tracked_agents is not None else {}
    )
    global_agents_table: Mapping[str, object] = (
        toml_table(global_agents, "agents") if global_agents is not None else {}
    )
    local_table: Mapping[str, object] = (
        toml_table(local_agents, "agents") if local_agents is not None else {}
    )
    for leaf in agent_setting_leaves(agents):
        origins[leaf] = _leaf_origin(
            leaf,
            tracked_table,
            global_agents_table,
            local_table,
            source_file=source_file,
            commit=commit,
            global_file=global_file,
            local_file=local_file,
        )
    return origins


def _winning_origin(
    key: str,
    tracked: Mapping[str, object],
    global_table: Mapping[str, object],
    local: Mapping[str, object],
    *,
    source_file: str,
    commit: str | None,
    global_file: str | None,
    local_file: str,
    overrides: Mapping[str, object],
) -> SettingOrigin:
    if key in overrides:
        return SettingOrigin("run", None, None, key)
    if machine_value(local, key) is not None:
        return SettingOrigin("local", local_file, None, key)
    if machine_value(global_table, key) is not None and global_file is not None:
        return SettingOrigin("global", global_file, None, key)
    table_name, field = key.split(".", 1)
    table = tracked.get(table_name)
    if is_string_mapping(table) and field in table:
        return SettingOrigin("project", source_file, commit, key)
    return SettingOrigin("default", None, None, key)


def _wait_origin(
    key: str,
    tracked: Mapping[str, object],
    global_table: Mapping[str, object],
    local: Mapping[str, object],
    *,
    source_file: str,
    commit: str | None,
    global_file: str | None,
    local_file: str,
    overrides: Mapping[str, object],
) -> SettingOrigin:
    if key in overrides:
        return SettingOrigin("run", None, None, key)
    if machine_value(local, key) is not None:
        return SettingOrigin("local", local_file, None, key)
    if machine_value(global_table, key) is not None and global_file is not None:
        return SettingOrigin("global", global_file, None, key)
    table_name, field = key.split(".", 1)
    table = tracked.get(table_name)
    if is_string_mapping(table) and field in table:
        return SettingOrigin("project", source_file, commit, key)
    job_table = tracked.get("deliver")
    if is_string_mapping(job_table) and "job_timeout_s" in job_table:
        return SettingOrigin("project", source_file, commit, "deliver.job_timeout_s")
    return SettingOrigin("default", None, None, "deliver.job_timeout_s")


def resolve_from_layers(
    project: ProjectConfig,
    tracked: Mapping[str, object],
    global_table: Mapping[str, object],
    local: Mapping[str, object],
    *,
    source_file: str,
    commit: str | None,
    global_file: str | None,
    local_file: str,
    overrides: Mapping[str, object] | None = None,
) -> ResolvedSettings:
    return _resolved(
        project,
        tracked,
        global_table,
        local,
        source_file=source_file,
        commit=commit,
        global_file=global_file,
        local_file=local_file,
        overrides=overrides,
    )


def _leaf_origin(
    leaf: str,
    tracked: Mapping[str, object],
    global_table: Mapping[str, object],
    local: Mapping[str, object],
    *,
    source_file: str,
    commit: str | None,
    global_file: str | None,
    local_file: str,
) -> SettingOrigin:
    path = leaf.split(".")[1:]
    if _has_path(local, path):
        return SettingOrigin("local", local_file, None, leaf)
    if global_file is not None and _has_path(global_table, path):
        return SettingOrigin("global", global_file, None, leaf)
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
    for leaf in agent_setting_leaves(agents):
        if leaf not in found:
            found[leaf] = SettingOrigin("default", None, None, leaf)
    return found


def agent_setting_leaves(agents: AgentSettings) -> tuple[str, ...]:
    leaves: list[str] = []
    for name, runner in agents.runners.items():
        if runner.generated:
            continue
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
    leaves.append("agents.enabled_providers")
    leaves.append("agents.models")
    leaves.append("agents.tier_order")
    for name in agents.tiers:
        leaves.append(f"agents.tiers.{name}.pool")
        leaves.append(f"agents.tiers.{name}.models")
        leaves.append(f"agents.tiers.{name}.policy")
        leaves.append(f"agents.tiers.{name}.weights")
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
