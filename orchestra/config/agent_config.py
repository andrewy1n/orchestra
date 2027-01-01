"""Runner pool settings from `[agents]` in orchestra.toml and orchestra.local.toml."""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from orchestra.canon.config import SettingField
from orchestra.canon.extensions import PluginCatalogError, resolve_plugin
from orchestra.config.project_config import (
    CONFIG_PATH,
    DeliverSettings,
    ProjectConfigError,
    is_string_mapping,
    load_toml,
    optional_string,
    positive_int,
    string_list,
    toml_table,
)
from orchestra.tools.errors import ToolError
from orchestra.tools.git import Git

LOCAL_CONFIG_PATH = "orchestra.local.toml"
DEFAULT_QUOTA_WAIT_MAX_SECONDS = 900
DEFAULT_PAUSE_AFTER_FAULTS = 3
DEFAULT_COOLDOWN_SECONDS = 900
SINGLE_RUNNER_TIER = "default"
Policy = Literal["preference", "least-used", "round-robin", "weighted"]
POLICIES: tuple[Policy, ...] = ("preference", "least-used", "round-robin", "weighted")
SIZES = ("XS", "S", "M", "L", "XL")
REQUIRED_ROLES = ("repair", "review")
ROLES = (*REQUIRED_ROLES, "outcome", "triage", "plan")
_WINDOW_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400}
_AGENT_SOURCES = (CONFIG_PATH, LOCAL_CONFIG_PATH)
AGENT_FIELDS: tuple[SettingField, ...] = (
    SettingField(
        "runners", "table", None, None, _AGENT_SOURCES, "Named runners that can take a job."
    ),
    SettingField("tier_order", "list", None, None, _AGENT_SOURCES, "Tiers from first try to last."),
    SettingField("tiers", "table", None, None, _AGENT_SOURCES, "Runner pools and pick policies."),
    SettingField("sizes", "table", None, None, _AGENT_SOURCES, "Tier used for each task size."),
    SettingField(
        "profiles", "table", (), None, _AGENT_SOURCES, "Named runner constraints for a task."
    ),
    SettingField("roles", "table", None, None, _AGENT_SOURCES, "Tier used for each job role."),
    SettingField(
        "quota_wait_max_s",
        "int",
        DEFAULT_QUOTA_WAIT_MAX_SECONDS,
        None,
        _AGENT_SOURCES,
        "Seconds a job may wait for runner quota.",
    ),
    SettingField(
        "pause_after_faults",
        "int",
        DEFAULT_PAUSE_AFTER_FAULTS,
        None,
        _AGENT_SOURCES,
        "Runner faults that pause a runner.",
    ),
    SettingField(
        "cooldown_s",
        "int",
        DEFAULT_COOLDOWN_SECONDS,
        None,
        _AGENT_SOURCES,
        "Seconds a paused runner stays unavailable.",
    ),
)
AGENT_RUNNER_FIELDS: tuple[SettingField, ...] = (
    SettingField("adapter", "str", None, None, _AGENT_SOURCES, "Agent CLI plugin of the runner."),
    SettingField("model", "str", None, None, _AGENT_SOURCES, "Model passed to the runner adapter."),
    SettingField("tags", "list", (), None, _AGENT_SOURCES, "Tags that a job route can require."),
    SettingField("context", "int", None, None, _AGENT_SOURCES, "Context window of the runner."),
    SettingField(
        "weight", "int", 1, None, _AGENT_SOURCES, "Weight of the runner in a weighted pool."
    ),
    SettingField("quota", "table", None, None, _AGENT_SOURCES, "Job quota of the runner."),
)
AGENT_QUOTA_FIELDS: tuple[SettingField, ...] = (
    SettingField(
        "window",
        "str",
        None,
        None,
        _AGENT_SOURCES,
        "Quota window as a positive integer with s, m, h or d.",
    ),
    SettingField(
        "max_jobs", "int", None, None, _AGENT_SOURCES, "Jobs allowed in one quota window."
    ),
)
AGENT_TIER_FIELDS: tuple[SettingField, ...] = (
    SettingField("pool", "list", None, None, _AGENT_SOURCES, "Runners of the tier."),
    SettingField("policy", "str", None, None, _AGENT_SOURCES, "Pick policy of the tier."),
)
AGENT_PROFILE_FIELDS: tuple[SettingField, ...] = (
    SettingField("pool", "list", None, None, _AGENT_SOURCES, "Runners allowed by the profile."),
    SettingField(
        "min_context",
        "int",
        None,
        None,
        _AGENT_SOURCES,
        "Minimum context required by the profile.",
    ),
)


@dataclass(frozen=True)
class Quota:
    window_s: int
    max_jobs: int


@dataclass(frozen=True)
class RunnerSpec:
    name: str
    adapter: str
    model: str | None = None
    tags: frozenset[str] = frozenset()
    context: int | None = None
    weight: int = 1
    quota: Quota | None = None


@dataclass(frozen=True)
class TierSpec:
    pool: tuple[str, ...]
    policy: Policy


@dataclass(frozen=True)
class ProfileSpec:
    pool: tuple[str, ...] | None = None
    min_context: int | None = None


@dataclass(frozen=True)
class AgentSettings:
    runners: Mapping[str, RunnerSpec]
    tier_order: tuple[str, ...]
    tiers: Mapping[str, TierSpec]
    sizes: Mapping[str, str]
    roles: Mapping[str, str]
    profiles: Mapping[str, ProfileSpec]
    quota_wait_max_s: int = DEFAULT_QUOTA_WAIT_MAX_SECONDS
    pause_after_faults: int = DEFAULT_PAUSE_AFTER_FAULTS
    cooldown_s: int = DEFAULT_COOLDOWN_SECONDS


def load_agent_settings(worktree: Path, primary: Path) -> AgentSettings:
    """Merge the phase worktree's `[agents]` with the primary checkout's local file."""
    from orchestra.config.resolve import resolve_worktree

    return resolve_worktree(worktree, primary).agents


def load_agent_settings_at_revision(primary: Path, revision: str) -> AgentSettings:
    """The settings that a worktree of `revision` would give, without that worktree."""
    from orchestra.config.resolve import resolve_revision

    return resolve_revision(primary, revision).agents


def merged_agent_table(
    tracked: Mapping[str, object], local: Mapping[str, object]
) -> Mapping[str, object] | None:
    sources = [source["agents"] for source in (tracked, local) if "agents" in source]
    if not sources:
        return None
    merged: Mapping[str, object] = {}
    for source in sources:
        merged = _merge(merged, toml_table(source, "agents"))
    if "deliver" in tracked:
        for key in ("adapter", "model"):
            if key in toml_table(tracked["deliver"], "deliver"):
                raise ProjectConfigError(f"deliver.{key} cannot be set together with [agents]")
    return merged


def agent_settings_from_table(
    deliver: DeliverSettings, table: Mapping[str, object] | None
) -> AgentSettings:
    if table is None:
        return _single_runner(deliver)
    return _parse_agents(table)


def _single_runner(deliver: DeliverSettings) -> AgentSettings:
    name = deliver.adapter
    return AgentSettings(
        runners={name: RunnerSpec(name=name, adapter=name, model=deliver.model)},
        tier_order=(SINGLE_RUNNER_TIER,),
        tiers={SINGLE_RUNNER_TIER: TierSpec(pool=(name,), policy="preference")},
        sizes={size: SINGLE_RUNNER_TIER for size in SIZES},
        roles={role: SINGLE_RUNNER_TIER for role in REQUIRED_ROLES},
        profiles={},
    )


def _read_toml(path: Path) -> Mapping[str, object]:
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ProjectConfigError(f"cannot decode project config: {path}") from exc
    except OSError as exc:
        raise ProjectConfigError(f"cannot read project config: {path}") from exc
    return parse_toml(text, str(path))


def parse_toml(text: str, source: str) -> Mapping[str, object]:
    try:
        raw = load_toml(text)
    except ValueError as exc:
        raise ProjectConfigError(f"invalid TOML in {source}: {exc}") from exc
    return toml_table(raw, source)


def read_local_config(primary: Path) -> Mapping[str, object]:
    path = primary / LOCAL_CONFIG_PATH
    if not path.exists() and not path.is_symlink():
        return {}
    try:
        tracked = Git(primary).text("ls-files", "--", LOCAL_CONFIG_PATH)
    except ToolError as exc:
        raise ProjectConfigError(f"cannot tell whether git tracks {path}: {exc}") from exc
    if tracked:
        raise ProjectConfigError(f"git tracks {path}; {LOCAL_CONFIG_PATH} must stay untracked")
    local = _read_toml(path)
    if others := [key for key in local if key not in ("agents", "dashboard")]:
        raise ProjectConfigError(
            f"{path} may set [agents] and [dashboard] only, not: {', '.join(others)}"
        )
    return local


def _merge(base: Mapping[str, object], override: Mapping[str, object]) -> Mapping[str, object]:
    merged = dict(base)
    for key, value in override.items():
        current = merged.get(key)
        if is_string_mapping(current) and is_string_mapping(value):
            merged[key] = _merge(current, value)
        else:
            merged[key] = value
    return merged


def _known_keys(raw: Mapping[str, object], keys: Collection[str], label: str) -> None:
    for key in raw:
        if key not in keys:
            raise ProjectConfigError(f"{label} has an unknown key: {key}; use {', '.join(keys)}")


def _parse_agents(raw: Mapping[str, object]) -> AgentSettings:
    _known_keys(raw, tuple(field.name for field in AGENT_FIELDS), "agents")
    runners = {
        name: _parse_runner(name, value)
        for name, value in toml_table(raw.get("runners"), "agents.runners").items()
    }
    tiers = {
        name: _parse_tier(value, runners, f"agents.tiers.{name}")
        for name, value in toml_table(raw.get("tiers"), "agents.tiers").items()
    }
    profiles = {
        name: _parse_profile(value, runners, f"agents.profiles.{name}")
        for name, value in toml_table(raw.get("profiles", {}), "agents.profiles").items()
    }
    return AgentSettings(
        runners=runners,
        tier_order=_parse_tier_order(raw.get("tier_order"), tiers),
        tiers=tiers,
        sizes=_parse_tier_map(raw.get("sizes"), SIZES, SIZES, tiers, "agents.sizes"),
        roles=_parse_tier_map(raw.get("roles"), ROLES, REQUIRED_ROLES, tiers, "agents.roles"),
        profiles=profiles,
        quota_wait_max_s=_non_negative_int(
            raw.get("quota_wait_max_s", DEFAULT_QUOTA_WAIT_MAX_SECONDS), "agents.quota_wait_max_s"
        ),
        pause_after_faults=positive_int(
            raw.get("pause_after_faults", DEFAULT_PAUSE_AFTER_FAULTS), "agents.pause_after_faults"
        ),
        cooldown_s=_non_negative_int(
            raw.get("cooldown_s", DEFAULT_COOLDOWN_SECONDS), "agents.cooldown_s"
        ),
    )


def _parse_runner(name: str, value: object) -> RunnerSpec:
    label = f"agents.runners.{name}"
    raw = toml_table(value, label)
    _known_keys(raw, tuple(field.name for field in AGENT_RUNNER_FIELDS), label)
    adapter = optional_string(raw, "adapter", label)
    if adapter is None:
        raise ProjectConfigError(f"{label}.adapter is required")
    try:
        resolve_plugin("conductor.agent", adapter, key=f"{label}.adapter")
    except PluginCatalogError as exc:
        raise ProjectConfigError(str(exc)) from exc
    context = raw.get("context")
    quota = raw.get("quota")
    return RunnerSpec(
        name=name,
        adapter=adapter,
        model=optional_string(raw, "model", label),
        tags=frozenset(string_list(raw.get("tags", []), f"{label}.tags")),
        context=None if context is None else positive_int(context, f"{label}.context"),
        weight=positive_int(raw.get("weight", 1), f"{label}.weight"),
        quota=None if quota is None else _parse_quota(quota, f"{label}.quota"),
    )


def _parse_quota(value: object, label: str) -> Quota:
    raw = toml_table(value, label)
    _known_keys(raw, tuple(field.name for field in AGENT_QUOTA_FIELDS), label)
    window = raw.get("window")
    match = re.fullmatch(r"([0-9]+)([smhd])", window) if isinstance(window, str) else None
    if match is None or int(match[1]) == 0:
        raise ProjectConfigError(
            f"{label}.window must be a positive integer with s, m, h or d, got {window!r}"
        )
    return Quota(
        window_s=int(match[1]) * _WINDOW_SECONDS[match[2]],
        max_jobs=positive_int(raw.get("max_jobs"), f"{label}.max_jobs"),
    )


def _parse_pool(value: object, runners: Collection[str], label: str) -> tuple[str, ...]:
    pool = string_list(value, label)
    if not pool:
        raise ProjectConfigError(f"{label} must name at least one runner")
    for name in pool:
        if name not in runners:
            raise ProjectConfigError(f"{label} names an undefined runner: {name}")
    return pool


def _parse_tier(value: object, runners: Collection[str], label: str) -> TierSpec:
    raw = toml_table(value, label)
    _known_keys(raw, tuple(field.name for field in AGENT_TIER_FIELDS), label)
    return TierSpec(
        pool=_parse_pool(raw.get("pool"), runners, f"{label}.pool"),
        policy=_parse_policy(raw.get("policy"), f"{label}.policy"),
    )


def _parse_policy(value: object, label: str) -> Policy:
    for policy in POLICIES:
        if value == policy:
            return policy
    raise ProjectConfigError(f"{label} must be one of {', '.join(POLICIES)}, got {value!r}")


def _parse_profile(value: object, runners: Collection[str], label: str) -> ProfileSpec:
    raw = toml_table(value, label)
    _known_keys(raw, tuple(field.name for field in AGENT_PROFILE_FIELDS), label)
    pool = raw.get("pool")
    min_context = raw.get("min_context")
    return ProfileSpec(
        pool=None if pool is None else _parse_pool(pool, runners, f"{label}.pool"),
        min_context=None
        if min_context is None
        else positive_int(min_context, f"{label}.min_context"),
    )


def _tier_reference(value: object, tiers: Collection[str], label: str) -> str:
    if not isinstance(value, str):
        raise ProjectConfigError(f"{label} must be a tier name")
    if value not in tiers:
        raise ProjectConfigError(f"{label} names an undefined tier: {value}")
    return value


def _parse_tier_order(value: object, tiers: Collection[str]) -> tuple[str, ...]:
    order = string_list(value, "agents.tier_order")
    for name in order:
        _tier_reference(name, tiers, "agents.tier_order")
        if order.count(name) > 1:
            raise ProjectConfigError(f"agents.tier_order lists a tier twice: {name}")
    if missing := [name for name in tiers if name not in order]:
        raise ProjectConfigError(f"agents.tier_order is missing tiers: {', '.join(missing)}")
    return order


def _parse_tier_map(
    value: object,
    keys: Collection[str],
    required: Collection[str],
    tiers: Collection[str],
    label: str,
) -> dict[str, str]:
    raw = toml_table(value, label)
    _known_keys(raw, keys, label)
    if missing := [key for key in required if key not in raw]:
        raise ProjectConfigError(f"{label} is missing: {', '.join(missing)}")
    return {key: _tier_reference(name, tiers, f"{label}.{key}") for key, name in raw.items()}


def _non_negative_int(value: object, label: str) -> int:
    if type(value) is not int or value < 0:
        raise ProjectConfigError(f"{label} must be a non-negative integer")
    return value
