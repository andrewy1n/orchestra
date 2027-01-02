"""Check runner and routing settings from orchestra.toml and orchestra.local.toml."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from orchestra.canon.extensions import PluginCatalogError, resolve_plugin, validate_plugin_config
from orchestra.canon.types import JsonObject, JsonValue
from orchestra.config.agent_config import read_local_config
from orchestra.config.project_config import (
    CONFIG_PATH,
    ProjectConfigError,
    is_string_mapping,
    load_project_config,
    load_toml,
    optional_string,
    string_list,
    toml_table,
)

CheckRunnerPolicy = Literal["fastest", "preference"]
POLICIES: tuple[CheckRunnerPolicy, ...] = ("fastest", "preference")
DEFAULT_CHECK_RUNNER = "local"
_WINDOW_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


@dataclass(frozen=True)
class CheckRunnerSpec:
    name: str
    adapter: str
    config: JsonObject = field(default_factory=lambda: {})


@dataclass(frozen=True)
class CheckRouting:
    runners: Mapping[str, CheckRunnerSpec]
    pool: tuple[str, ...] = (DEFAULT_CHECK_RUNNER,)
    policy: CheckRunnerPolicy = "preference"
    prefer_remote_within_s: int | None = None

    @property
    def runner(self) -> CheckRunnerSpec:
        return self.runners[self.pool[0]]

    @property
    def prefer_remote_within(self) -> int | None:
        return self.prefer_remote_within_s


def load_check_routing(worktree: Path, primary: Path) -> CheckRouting:
    """Merge the worktree's and the primary checkout's check runner tables."""
    load_project_config(worktree)
    tracked = _read_toml(worktree / CONFIG_PATH)
    local = read_local_config(primary)
    tracked_verification = _optional_table(tracked.get("verification"), "verification")
    local_verification = _optional_table(local.get("verification"), "verification")
    runners_raw: Mapping[str, object] = {}
    routing_raw: Mapping[str, object] = {}
    for source in (tracked_verification, local_verification):
        if "runners" in source:
            runners_raw = _merge(runners_raw, toml_table(source["runners"], "verification.runners"))
        if "routing" in source:
            routing_raw = _merge(routing_raw, toml_table(source["routing"], "verification.routing"))
    return _parse_routing(runners_raw, routing_raw)


def _read_toml(path: Path) -> Mapping[str, object]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ProjectConfigError(f"cannot read project config: {path}") from exc
    try:
        raw = load_toml(text)
    except ValueError as exc:
        raise ProjectConfigError(f"invalid TOML in {path}: {exc}") from exc
    return toml_table(raw, str(path))


def _optional_table(value: object, label: str) -> Mapping[str, object]:
    if value is None:
        return {}
    return toml_table(value, label)


def _merge(base: Mapping[str, object], override: Mapping[str, object]) -> Mapping[str, object]:
    merged = dict(base)
    for key, value in override.items():
        current = merged.get(key)
        if is_string_mapping(current) and is_string_mapping(value):
            merged[key] = _merge(current, value)
        else:
            merged[key] = value
    return merged


def _parse_routing(
    runners_raw: Mapping[str, object], routing_raw: Mapping[str, object]
) -> CheckRouting:
    specs: dict[str, CheckRunnerSpec] = {
        DEFAULT_CHECK_RUNNER: CheckRunnerSpec(DEFAULT_CHECK_RUNNER, DEFAULT_CHECK_RUNNER)
    }
    for name, value in runners_raw.items():
        label = f"verification.runners.{name}"
        raw = toml_table(value, label)
        for key in raw:
            if key not in ("adapter", "config"):
                raise ProjectConfigError(f"{label}.{key} is an unknown key; use adapter or config")
        adapter = optional_string(raw, "adapter", label)
        if adapter is None:
            raise ProjectConfigError(f"{label}.adapter is required")
        if name == DEFAULT_CHECK_RUNNER and adapter != DEFAULT_CHECK_RUNNER:
            raise ProjectConfigError(f"{label}.adapter must be {DEFAULT_CHECK_RUNNER}")
        config = _config_object(raw.get("config", {}), f"{label}.config")
        try:
            registration = resolve_plugin("conductor.check_runner", adapter, key=f"{label}.adapter")
            validate_plugin_config(
                adapter, registration.descriptor.config_shape, config, key=f"{label}.config"
            )
        except PluginCatalogError as exc:
            raise ProjectConfigError(str(exc)) from exc
        specs[name] = CheckRunnerSpec(name, adapter, config)
    raw_routing = toml_table(routing_raw, "verification.routing")
    for key in raw_routing:
        if key not in ("pool", "policy", "prefer_remote_within"):
            raise ProjectConfigError(
                f"verification.routing.{key} is an unknown key; "
                "use pool, policy or prefer_remote_within"
            )
    pool = string_list(raw_routing.get("pool", [DEFAULT_CHECK_RUNNER]), "verification.routing.pool")
    if not pool:
        raise ProjectConfigError("verification.routing.pool must name at least one runner")
    seen_pool: set[str] = set()
    for name in pool:
        if name not in specs:
            raise ProjectConfigError(f"verification.routing.pool names an undefined runner: {name}")
        if name in seen_pool:
            raise ProjectConfigError(
                f"verification.routing.pool names a runner more than once: {name}"
            )
        seen_pool.add(name)
    policy = _parse_policy(raw_routing.get("policy", "preference"))
    prefer = raw_routing.get("prefer_remote_within")
    prefer_s = None if prefer is None else _duration_seconds(prefer)
    if prefer_s is not None and policy != "fastest":
        raise ProjectConfigError(
            "verification.routing.prefer_remote_within is valid only with the policy fastest"
        )
    return CheckRouting(specs, pool, policy, prefer_s)


def _parse_policy(value: object) -> CheckRunnerPolicy:
    for policy in POLICIES:
        if value == policy:
            return policy
    raise ProjectConfigError(
        f"verification.routing.policy must be fastest or preference, got {value!r}"
    )


def _duration_seconds(value: object) -> int:
    match = re.fullmatch(r"([0-9]+)([smhd])", value) if isinstance(value, str) else None
    if match is None or int(match[1]) == 0:
        raise ProjectConfigError(
            "verification.routing.prefer_remote_within must be a positive integer "
            f"with s, m, h or d, got {value!r}"
        )
    return int(match[1]) * _WINDOW_SECONDS[match[2]]


def _config_object(value: object, label: str) -> JsonObject:
    raw = toml_table(value, label)
    return {key: _json_value(item, f"{label}.{key}") for key, item in raw.items()}


def _json_value(value: object, label: str) -> JsonValue:
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, list):
        return [_json_value(item, label) for item in value]  # pyright: ignore[reportUnknownArgumentType, reportUnknownVariableType]  # TOML lists are dynamic until validated.
    if is_string_mapping(value):
        return {key: _json_value(item, f"{label}.{key}") for key, item in value.items()}
    if isinstance(value, dict):
        raise ProjectConfigError(f"{label} contains a non-string key")
    raise ProjectConfigError(f"{label} must contain only JSON values")
