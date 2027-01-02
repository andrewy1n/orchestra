"""Runner pool settings from `[agents]` in project, global and local files."""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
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

LOCAL_CONFIG_PATH = "orchestra.local.toml"
DEFAULT_QUOTA_WAIT_MAX_SECONDS = 900
DEFAULT_PAUSE_AFTER_FAULTS = 3
DEFAULT_COOLDOWN_SECONDS = 900
SINGLE_RUNNER_TIER = "default"
Policy = Literal["preference", "least-used", "round-robin", "weighted"]
POLICIES: tuple[Policy, ...] = ("preference", "least-used", "round-robin", "weighted")
SIZES = ("XS", "S", "M", "L", "XL")
REQUIRED_ROLES = ("repair", "review")
ROLES = (*REQUIRED_ROLES, "outcome", "triage", "plan", "tour")
_WINDOW_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400}
_AGENT_SOURCES = (CONFIG_PATH, "~/.canon/config.toml", LOCAL_CONFIG_PATH)
AGENT_FIELDS: tuple[SettingField, ...] = (
    SettingField(
        "runners", "table", None, None, _AGENT_SOURCES, "Named runners that can take a job."
    ),
    SettingField(
        "enabled_providers",
        "list",
        (),
        None,
        _AGENT_SOURCES,
        "Providers enabled for discovered model selection.",
    ),
    SettingField(
        "models",
        "list",
        (),
        None,
        _AGENT_SOURCES,
        "Metadata for models selected by a tier.",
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
AGENT_MODEL_FIELDS: tuple[SettingField, ...] = (
    SettingField("provider", "str", None, None, _AGENT_SOURCES, "Provider of the selected model."),
    SettingField("model", "str", None, None, _AGENT_SOURCES, "Model id passed to the provider."),
    SettingField("tags", "list", (), None, _AGENT_SOURCES, "Tags that a job route can require."),
    SettingField("context", "int", None, None, _AGENT_SOURCES, "Context window of the model."),
    SettingField(
        "weight",
        "int",
        1,
        None,
        _AGENT_SOURCES,
        "Weight of the generated runner in a weighted pool.",
    ),
    SettingField(
        "quota", "table", None, None, _AGENT_SOURCES, "Job quota of the generated runner."
    ),
)
AGENT_TIER_FIELDS: tuple[SettingField, ...] = (
    SettingField("pool", "list", None, None, _AGENT_SOURCES, "Runners of the tier."),
    SettingField(
        "models", "list", (), None, _AGENT_SOURCES, "Model references selected by the tier."
    ),
    SettingField("policy", "str", None, None, _AGENT_SOURCES, "Pick policy of the tier."),
    SettingField(
        "weights",
        "table",
        None,
        None,
        _AGENT_SOURCES,
        "Per-runner weights for the weighted policy.",
    ),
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
class ModelSpec:
    provider: str
    model: str
    tags: frozenset[str] = frozenset()
    context: int | None = None
    weight: int = 1
    quota: Quota | None = None

    @property
    def reference(self) -> str:
        return f"{self.provider}:{self.model}"


@dataclass(frozen=True)
class RunnerSpec:
    name: str
    adapter: str
    model: str | None = None
    tags: frozenset[str] = frozenset()
    context: int | None = None
    weight: int = 1
    quota: Quota | None = None
    generated: bool = False


@dataclass(frozen=True)
class TierSpec:
    pool: tuple[str, ...]
    policy: Policy
    weights: Mapping[str, int] = field(default_factory=dict[str, int])
    models: tuple[str, ...] = ()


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
    enabled_providers: tuple[str, ...] = ()
    models: tuple[ModelSpec, ...] = ()


def enabled_provider_names(settings: AgentSettings) -> frozenset[str]:
    return frozenset(settings.enabled_providers) | {
        runner.adapter for runner in settings.runners.values()
    }


def load_agent_settings(worktree: Path, primary: Path) -> AgentSettings:
    """Merge the phase worktree's `[agents]` with the primary checkout's local file."""
    from orchestra.config.resolve import resolve_worktree

    return resolve_worktree(worktree, primary).agents


def load_agent_settings_at_revision(primary: Path, revision: str) -> AgentSettings:
    """The settings that a worktree of `revision` would give, without that worktree."""
    from orchestra.config.resolve import resolve_revision

    return resolve_revision(primary, revision).agents


def merged_agent_table(
    tracked: Mapping[str, object],
    local: Mapping[str, object],
    global_table: Mapping[str, object] | None = None,
) -> Mapping[str, object] | None:
    layers = (tracked, global_table or {}, local)
    sources = [source["agents"] for source in layers if "agents" in source]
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


def parse_toml(text: str, source: str) -> Mapping[str, object]:
    try:
        raw = load_toml(text)
    except ValueError as exc:
        raise ProjectConfigError(f"invalid TOML in {source}: {exc}") from exc
    return toml_table(raw, source)


def read_local_config(primary: Path) -> Mapping[str, object]:
    from orchestra.config.machine_config import read_local_config as read_machine_local

    table, _path = read_machine_local(primary)
    return table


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
    runners_raw = raw.get("runners")
    runners = (
        {}
        if runners_raw is None
        else {
            name: _parse_runner(name, value)
            for name, value in toml_table(runners_raw, "agents.runners").items()
        }
    )
    enabled_providers = _parse_enabled_providers(raw.get("enabled_providers"))
    models = _parse_models(raw.get("models"))
    enabled = frozenset(enabled_providers) | {runner.adapter for runner in runners.values()}
    metadata = {spec.reference: spec for spec in models}
    explicit = frozenset(runners)
    generated: dict[str, RunnerSpec] = {}
    raw_tiers = toml_table(raw.get("tiers"), "agents.tiers")
    for name, value in raw_tiers.items():
        _prepare_tier(
            value,
            enabled,
            metadata,
            explicit,
            generated,
            f"agents.tiers.{name}",
        )
    runners.update(generated)
    tiers = {
        name: _parse_tier(value, runners, f"agents.tiers.{name}")
        for name, value in raw_tiers.items()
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
        enabled_providers=enabled_providers,
        models=models,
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


def _parse_enabled_providers(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    names = string_list(value, "agents.enabled_providers")
    seen: set[str] = set()
    for name in names:
        if name in seen:
            raise ProjectConfigError(f"agents.enabled_providers lists a provider twice: {name}")
        seen.add(name)
        try:
            resolve_plugin("conductor.agent", name, key="agents.enabled_providers")
        except PluginCatalogError as exc:
            raise ProjectConfigError(str(exc)) from exc
    return names


def _parse_models(value: object) -> tuple[ModelSpec, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ProjectConfigError("agents.models must be a list of tables")
    models: list[ModelSpec] = []
    seen: set[tuple[str, str]] = set()
    for index, item in enumerate(value):  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]  # TOML parser values are dynamic until validated.
        spec = _parse_model(item, f"agents.models.{index}")  # pyright: ignore[reportUnknownArgumentType]  # TOML parser values are dynamic until validated.
        key = (spec.provider, spec.model)
        if key in seen:
            raise ProjectConfigError(
                f"agents.models lists a model twice: {spec.provider}:{spec.model}"
            )
        seen.add(key)
        models.append(spec)
    return tuple(models)


def _parse_model(value: object, label: str) -> ModelSpec:
    raw = toml_table(value, label)
    _known_keys(raw, tuple(field.name for field in AGENT_MODEL_FIELDS), label)
    provider = optional_string(raw, "provider", label)
    model = optional_string(raw, "model", label)
    if provider is None:
        raise ProjectConfigError(f"{label}.provider is required")
    if model is None:
        raise ProjectConfigError(f"{label}.model is required")
    try:
        resolve_plugin("conductor.agent", provider, key=f"{label}.provider")
    except PluginCatalogError as exc:
        raise ProjectConfigError(str(exc)) from exc
    context = raw.get("context")
    quota = raw.get("quota")
    return ModelSpec(
        provider=provider,
        model=model,
        tags=frozenset(string_list(raw.get("tags", []), f"{label}.tags")),
        context=None if context is None else positive_int(context, f"{label}.context"),
        weight=positive_int(raw.get("weight", 1), f"{label}.weight"),
        quota=None if quota is None else _parse_quota(quota, f"{label}.quota"),
    )


def _parse_model_reference(value: str, label: str) -> tuple[str, str]:
    provider, separator, model = value.partition(":")
    if not separator or not provider or not model:
        raise ProjectConfigError(f"{label} entries must be <provider>:<model>, got {value!r}")
    return provider, model


def _generate_runner(
    reference: str,
    *,
    enabled: Collection[str],
    metadata: Mapping[str, ModelSpec],
    explicit: Collection[str],
    generated: dict[str, RunnerSpec],
    label: str,
) -> None:
    if reference in generated:
        return
    if reference in explicit:
        raise ProjectConfigError(f"{label} generates a runner that already exists: {reference}")
    provider, model = _parse_model_reference(reference, label)
    try:
        resolve_plugin("conductor.agent", provider, key=label)
    except PluginCatalogError as exc:
        raise ProjectConfigError(str(exc)) from exc
    if provider not in enabled:
        raise ProjectConfigError(
            f"{label}: provider {provider} is not enabled; "
            "add it to agents.enabled_providers or an explicit runner"
        )
    spec = metadata.get(reference)
    generated[reference] = RunnerSpec(
        name=reference,
        adapter=provider,
        model=model,
        tags=frozenset() if spec is None else spec.tags,
        context=None if spec is None else spec.context,
        weight=1 if spec is None else spec.weight,
        quota=None if spec is None else spec.quota,
        generated=True,
    )


def _parse_tier_models(
    value: object,
    *,
    enabled: Collection[str],
    metadata: Mapping[str, ModelSpec],
    explicit: Collection[str],
    generated: dict[str, RunnerSpec],
    label: str,
) -> tuple[str, ...]:
    models = string_list(value, f"{label}.models")
    if not models:
        raise ProjectConfigError(f"{label}.models must name at least one model")
    seen: set[str] = set()
    for reference in models:
        if reference in seen:
            raise ProjectConfigError(f"{label}.models lists a model twice: {reference}")
        seen.add(reference)
        _generate_runner(
            reference,
            enabled=enabled,
            metadata=metadata,
            explicit=explicit,
            generated=generated,
            label=f"{label}.models",
        )
    return models


def _parse_weights(value: object, pool: Collection[str], label: str) -> Mapping[str, int]:
    if value is None:
        return MappingProxyType({})
    raw = toml_table(value, label)
    weights: dict[str, int] = {}
    for name, weight in raw.items():
        if name not in pool:
            raise ProjectConfigError(f"{label} names a runner outside the pool: {name}")
        weights[name] = positive_int(weight, f"{label}.{name}")
    return MappingProxyType(weights)


def _tier_table(value: object, label: str) -> Mapping[str, object]:
    raw = toml_table(value, label)
    _known_keys(raw, tuple(field.name for field in AGENT_TIER_FIELDS), label)
    if ("pool" in raw) == ("models" in raw):
        raise ProjectConfigError(f"{label} must set exactly one of pool or models")
    return raw


def _prepare_tier(
    value: object,
    enabled: Collection[str],
    metadata: Mapping[str, ModelSpec],
    explicit: Collection[str],
    generated: dict[str, RunnerSpec],
    label: str,
) -> None:
    raw = _tier_table(value, label)
    if "models" in raw:
        _parse_tier_models(
            raw.get("models"),
            enabled=enabled,
            metadata=metadata,
            explicit=explicit,
            generated=generated,
            label=label,
        )


def _parse_tier(value: object, runners: Collection[str], label: str) -> TierSpec:
    raw = _tier_table(value, label)
    models: tuple[str, ...] = ()
    if "models" in raw:
        models = string_list(raw.get("models"), f"{label}.models")
        pool = models
    else:
        pool = _parse_pool(raw.get("pool"), runners, f"{label}.pool")
    return TierSpec(
        pool=pool,
        policy=_parse_policy(raw.get("policy"), f"{label}.policy"),
        weights=_parse_weights(raw.get("weights"), pool, f"{label}.weights"),
        models=models,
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
