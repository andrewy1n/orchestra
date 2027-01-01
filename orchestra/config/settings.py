"""Describe, validate, preview, apply and reset scoped settings."""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal, TypeGuard

if TYPE_CHECKING:
    from tomlkit.items import Table
    from tomlkit.toml_document import TOMLDocument

from orchestra.config.agent_config import ModelSpec, Quota, enabled_provider_names
from orchestra.config.machine_config import (
    global_config_path,
    local_config_path,
    read_local_config,
)
from orchestra.config.project_config import (
    CONFIG_PATH,
    DELIVER_FIELDS,
    LAND_FIELDS,
    QUEUE_FIELDS,
    ProjectConfigError,
    is_string_mapping,
)
from orchestra.config.providers import ProvidersResult, discover_providers
from orchestra.config.resolve import (
    ResolvedSettings,
    SettingOrigin,
    agent_setting_leaves,
    resolve_from_layers,
    resolve_revision,
    resolve_worktree,
)
from orchestra.tools.cli_tool import ProcessLock
from orchestra.tools.errors import OrchestraError, ToolError, ToolNotFoundError
from orchestra.tools.git import Git

Scope = Literal["project", "global", "local"]
Activation = Literal["phase-boundary", "next-queue-run", "next-command"]
ABSENT_REVISION = "absent"
_MACHINE_KEYS = frozenset(
    {
        "deliver.job_timeout_s",
        "deliver.fix_retries",
        "deliver.poll_interval_s",
        "land.merge_timeout_s",
        "queue.shutdown_timeout_s",
        "queue.parallel",
    }
)
_PHASE_BOUNDARY = frozenset(
    {
        "deliver.adapter",
        "deliver.model",
        "deliver.job_timeout_s",
        "deliver.fix_retries",
        "deliver.poll_interval_s",
        "land.merge_timeout_s",
    }
)
_NEXT_QUEUE = frozenset({"queue.shutdown_timeout_s", "queue.parallel"})
_SECRET_NAMES = frozenset({"token", "secret", "password", "credential", "api_key", "auth"})
_SECRET_SUFFIXES = ("_token", "_secret", "_password", "_credential", "_api_key", "_auth")


class SettingsStaleError(OrchestraError, ValueError):
    """The target settings file changed after the caller read its revision."""


@dataclass(frozen=True)
class SettingEntry:
    key: str
    value: object
    origin: SettingOrigin
    allowed_scopes: tuple[str, ...]
    writable_scopes: tuple[str, ...]
    activation: Activation
    redacted: bool
    redacted_paths: tuple[str, ...]

    def as_json(self) -> dict[str, object]:
        return {
            "key": self.key,
            "value": self.value,
            "origin": _origin_json(self.origin),
            "allowed_scopes": list(self.allowed_scopes),
            "writable_scopes": list(self.writable_scopes),
            "activation": self.activation,
            "redacted": self.redacted,
            "redacted_paths": list(self.redacted_paths),
        }


@dataclass(frozen=True)
class DescribeResult:
    worktree: str
    revision: str | None
    settings: tuple[SettingEntry, ...]

    def as_json(self) -> dict[str, object]:
        return {
            "worktree": self.worktree,
            "revision": self.revision,
            "settings": [entry.as_json() for entry in self.settings],
        }


@dataclass(frozen=True)
class ChangeEntry:
    key: str
    before: object
    value: object
    origin: SettingOrigin
    allowed_scopes: tuple[str, ...]
    writable_scopes: tuple[str, ...]
    activation: Activation
    redacted: bool
    redacted_paths: tuple[str, ...]

    def as_json(self) -> dict[str, object]:
        return {
            "key": self.key,
            "before": self.before,
            "value": self.value,
            "origin": _origin_json(self.origin),
            "allowed_scopes": list(self.allowed_scopes),
            "writable_scopes": list(self.writable_scopes),
            "activation": self.activation,
            "redacted": self.redacted,
            "redacted_paths": list(self.redacted_paths),
        }


@dataclass(frozen=True)
class PreviewResult:
    valid: bool
    scope: Scope
    file: str
    expected_revision: str
    changes: tuple[ChangeEntry, ...]

    def as_json(self) -> dict[str, object]:
        return {
            "valid": self.valid,
            "scope": self.scope,
            "file": self.file,
            "expected_revision": self.expected_revision,
            "changes": [change.as_json() for change in self.changes],
        }


@dataclass(frozen=True)
class ApplyResult:
    scope: Scope
    file: str
    revision: str
    changes: tuple[ChangeEntry, ...]

    def as_json(self) -> dict[str, object]:
        return {
            "scope": self.scope,
            "file": self.file,
            "revision": self.revision,
            "changes": [change.as_json() for change in self.changes],
        }


def describe(worktree: Path, revision: str | None = None) -> DescribeResult:
    try:
        resolved, local, local_file = _load(worktree, revision)
        entries = tuple(_entry(resolved, local, local_file, key) for key in _known_keys(resolved))
    except ProjectConfigError as exc:
        raise _sanitize_error(exc) from exc
    return DescribeResult(str(worktree), resolved.commit, entries)


def validate(
    worktree: Path,
    scope: str,
    changes: Mapping[str, object],
    revision: str | None = None,
) -> PreviewResult:
    try:
        return _preview(worktree, scope, changes, revision)
    except ProjectConfigError as exc:
        raise _sanitize_error(exc) from exc


def preview(
    worktree: Path,
    scope: str,
    changes: Mapping[str, object],
    revision: str | None = None,
) -> PreviewResult:
    try:
        return _preview(worktree, scope, changes, revision)
    except ProjectConfigError as exc:
        raise _sanitize_error(exc) from exc


def apply(
    worktree: Path,
    scope: str,
    changes: Mapping[str, object],
    expected_revision: str,
    revision: str | None = None,
) -> ApplyResult:
    try:
        return _write(worktree, scope, changes, expected_revision, revision, reset=False)
    except ProjectConfigError as exc:
        raise _sanitize_error(exc) from exc


def reset(
    worktree: Path,
    scope: str,
    keys: Sequence[str],
    expected_revision: str,
    revision: str | None = None,
) -> ApplyResult:
    changes = {key: None for key in keys}
    try:
        return _write(worktree, scope, changes, expected_revision, revision, reset=True)
    except ProjectConfigError as exc:
        raise _sanitize_error(exc) from exc


def providers(worktree: Path, revision: str | None = None) -> ProvidersResult:
    try:
        resolved, _local, _local_file = _load(worktree, revision)
        enabled = enabled_provider_names(resolved.agents)
        found = discover_providers(worktree, enabled=enabled)
    except ProjectConfigError as exc:
        raise _sanitize_error(exc) from exc
    return ProvidersResult(str(worktree), resolved.commit, found)


def file_revision(path: Path) -> str:
    if not path.exists() and not path.is_symlink():
        return ABSENT_REVISION
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _preview(
    worktree: Path,
    scope: str,
    changes: Mapping[str, object],
    revision: str | None,
) -> PreviewResult:
    parsed = _scope(scope)
    target = _target(worktree, parsed)
    current, local, local_file = _load(worktree, revision)
    _check_changes(current, parsed, changes, reset=False)
    candidate = _candidate_settings(worktree, parsed, changes, revision, reset=False)
    return PreviewResult(
        True,
        parsed,
        str(target),
        file_revision(target),
        _change_entries(current, candidate, local, local_file, changes),
    )


def _write(
    worktree: Path,
    scope: str,
    changes: Mapping[str, object],
    expected_revision: str,
    revision: str | None,
    *,
    reset: bool,
) -> ApplyResult:
    parsed = _scope(scope)
    target = _target(worktree, parsed)
    target.parent.mkdir(parents=True, exist_ok=True)
    with ProcessLock.open(target.parent) as lock:
        lock.acquire()
        current_bytes = _read_bytes(target)
        current_revision = (
            ABSENT_REVISION
            if current_bytes is None
            else "sha256:" + hashlib.sha256(current_bytes).hexdigest()
        )
        if current_revision != expected_revision:
            raise SettingsStaleError(f"stale settings revision for {target}")
        before, local, local_file = _load(worktree, revision)
        _check_changes(before, parsed, changes, reset=reset)
        document = _document(current_bytes)
        if reset:
            for key in changes:
                _delete_key(document, key)
        else:
            for key, value in changes.items():
                _set_key(document, key, value)
        import tomlkit

        text = tomlkit.dumps(document)
        candidate = _candidate_from_text(
            worktree, parsed, text, None if parsed == "project" else revision
        )
        _atomic_write(target, text)
        after = file_revision(target)
        return ApplyResult(
            parsed,
            str(target),
            after,
            _change_entries(before, candidate, local, local_file, changes),
        )


def _candidate_settings(
    worktree: Path,
    scope: Scope,
    changes: Mapping[str, object],
    revision: str | None,
    *,
    reset: bool,
) -> ResolvedSettings:
    target = _target(worktree, scope)
    document = _document(_read_bytes(target))
    if reset:
        for key in changes:
            _delete_key(document, key)
    else:
        for key, value in changes.items():
            _set_key(document, key, value)
    import tomlkit

    return _candidate_from_text(
        worktree, scope, tomlkit.dumps(document), None if scope == "project" else revision
    )


def _candidate_from_text(
    worktree: Path, scope: Scope, text: str, revision: str | None
) -> ResolvedSettings:
    primary = Git(worktree).primary_checkout()
    if scope == "project":
        return _resolve_texts(worktree, primary, project_text=text, revision=revision)
    return _resolve_texts(
        worktree,
        primary,
        project_text=None,
        revision=revision,
        global_text=text if scope == "global" else None,
        local_text=text if scope == "local" else None,
    )


def _revision_project(primary: Path, revision: str) -> tuple[str, str]:
    try:
        git = Git(primary)
        commit = git.resolve(revision)
        if commit is None:
            raise ProjectConfigError(f"cannot resolve commit {revision}")
        blob = git.show_bytes(commit, CONFIG_PATH)
        if blob is None:
            raise ProjectConfigError(f"cannot load {CONFIG_PATH} at commit {revision}")
        return blob.decode("utf-8"), commit
    except ToolNotFoundError as exc:
        raise ProjectConfigError("git executable not found while loading project config") from exc
    except ToolError as exc:
        raise ProjectConfigError(exc.stderr.strip() or str(exc)) from exc
    except UnicodeDecodeError as exc:
        raise ProjectConfigError(f"cannot decode {CONFIG_PATH} at {revision}: {exc}") from exc


def _revision_commit(primary: Path, revision: str) -> str:
    try:
        commit = Git(primary).resolve(revision)
    except ToolNotFoundError as exc:
        raise ProjectConfigError("git executable not found while loading project config") from exc
    except ToolError as exc:
        raise ProjectConfigError(exc.stderr.strip() or str(exc)) from exc
    if commit is None:
        raise ProjectConfigError(f"cannot resolve commit {revision}")
    return commit


def _resolve_texts(
    worktree: Path,
    primary: Path,
    *,
    project_text: str | None,
    revision: str | None,
    global_text: str | None = None,
    local_text: str | None = None,
) -> ResolvedSettings:
    from orchestra.config.agent_config import parse_toml
    from orchestra.config.machine_config import read_global_config, validate_machine_table
    from orchestra.config.project_config import parse_project_config

    if project_text is None:
        if revision is None:
            path = worktree / CONFIG_PATH
            tracked_text = path.read_text(encoding="utf-8")
            source = str(path)
            commit = None
            label = source
        else:
            tracked_text, commit = _revision_project(primary, revision)
            source = CONFIG_PATH
            label = f"{CONFIG_PATH} at {commit}"
    else:
        tracked_text = project_text
        if revision is None:
            source = str(worktree / CONFIG_PATH)
            commit = None
            label = source
        else:
            commit = _revision_commit(primary, revision)
            source = CONFIG_PATH
            label = f"{CONFIG_PATH} at {commit}"
    tracked = parse_toml(tracked_text, label)
    project = parse_project_config(tracked_text, source=label)
    if global_text is None:
        global_table, global_file = read_global_config()
    else:
        global_path = global_config_path()
        parsed_global: Mapping[str, object] = (
            parse_toml(global_text, str(global_path)) if global_text.strip() else {}
        )
        global_table = parsed_global
        if global_table:
            validate_machine_table(global_table, global_path, local=False)
        global_file = str(global_path)
    if local_text is None:
        local_table, local_file = read_local_config(primary)
    else:
        local_path = local_config_path(primary)
        parsed_local: Mapping[str, object] = (
            parse_toml(local_text, str(local_path)) if local_text.strip() else {}
        )
        local_table = parsed_local
        if local_table:
            validate_machine_table(local_table, local_path, local=True)
        local_file = str(local_path)
    return resolve_from_layers(
        project,
        tracked,
        global_table,
        local_table,
        source_file=source,
        commit=commit,
        global_file=global_file,
        local_file=local_file or str(local_config_path(primary)),
    )


def _load(
    worktree: Path, revision: str | None
) -> tuple[ResolvedSettings, Mapping[str, object], str]:
    primary = Git(worktree).primary_checkout()
    resolved = (
        resolve_worktree(worktree, primary)
        if revision is None
        else resolve_revision(primary, revision)
    )
    local, path = read_local_config(primary)
    return resolved, local, path or str(local_config_path(primary))


def _known_keys(resolved: ResolvedSettings) -> tuple[str, ...]:
    keys = [f"deliver.{field.name}" for field in DELIVER_FIELDS]
    keys.extend(f"land.{field.name}" for field in LAND_FIELDS)
    keys.extend(f"queue.{field.name}" for field in QUEUE_FIELDS)
    keys.extend(agent_setting_leaves(resolved.agents))
    keys.append("dashboard.merge_users")
    return tuple(keys)


def _entry(
    resolved: ResolvedSettings, local: Mapping[str, object], local_file: str, key: str
) -> SettingEntry:
    value, redacted, paths = _redact(_value(resolved, local, key), key)
    return SettingEntry(
        key,
        value,
        _origin(resolved, local, local_file, key),
        _allowed(key),
        _writable(key),
        _activation(key),
        redacted,
        paths,
    )


def _change_entries(
    before: ResolvedSettings,
    after: ResolvedSettings,
    local: Mapping[str, object],
    local_file: str,
    changes: Mapping[str, object],
) -> tuple[ChangeEntry, ...]:
    entries: list[ChangeEntry] = []
    for key in changes:
        previous, _, _ = _redact(_value(before, local, key), key)
        value, redacted, paths = _redact(_value(after, local, key), key)
        entries.append(
            ChangeEntry(
                key,
                previous,
                value,
                _origin(after, local, local_file, key),
                _allowed(key),
                _writable(key),
                _activation(key),
                redacted,
                paths,
            )
        )
    return tuple(entries)


def _value(resolved: ResolvedSettings, local: Mapping[str, object], key: str) -> object:
    if key == "dashboard.merge_users":
        dashboard = local.get("dashboard", {})
        if is_string_mapping(dashboard) and "merge_users" in dashboard:
            users = dashboard["merge_users"]
            if _is_object_list(users):
                return [item for item in users]
            return users
        return []
    if key == "land.config":
        return dict(resolved.project.land_config)
    if key.startswith("deliver."):
        return _deliver_value(resolved, key.split(".", 1)[1])
    if key == "land.adapter":
        return resolved.project.land_adapter
    if key == "land.merge":
        return resolved.project.merge_policy
    if key == "land.ui":
        return resolved.project.ui_policy
    if key == "land.milestone":
        return resolved.project.milestone_policy
    if key == "land.merge_timeout_s":
        return resolved.merge_timeout_s
    if key == "queue.shutdown_timeout_s":
        return resolved.shutdown_timeout_s
    if key == "queue.parallel":
        return resolved.queue_parallel
    if key.startswith("agents."):
        return _agent_value(resolved, key)
    raise ProjectConfigError(f"unknown setting: {key}")


def _deliver_value(resolved: ResolvedSettings, field: str) -> object:
    deliver = resolved.project.deliver
    if field == "adapter":
        return deliver.adapter
    if field == "model":
        return deliver.model
    if field == "job_timeout_s":
        return deliver.job_timeout_s
    if field == "fix_retries":
        return deliver.fix_retries
    if field == "poll_interval_s":
        return deliver.poll_interval_s
    if field == "sandbox":
        return deliver.sandbox
    if field == "sandbox_writable_paths":
        return list(deliver.sandbox_writable_paths)
    if field == "worktree_setup":
        return deliver.worktree_setup
    if field == "builder_checks":
        return list(deliver.builder_checks)
    raise ProjectConfigError(f"unknown setting: deliver.{field}")


def _agent_value(resolved: ResolvedSettings, key: str) -> object:
    if resolved.agents_table is not None:
        found = _lookup(resolved.agents_table, key.split(".")[1:])
        if found is not _MISSING:
            return _jsonish(found)
    return _jsonish(_agent_from_settings(resolved, key))


_MISSING = object()


def _agent_from_settings(resolved: ResolvedSettings, key: str) -> object:
    parts = key.split(".")
    agents = resolved.agents
    if parts[1] == "runners":
        runner = agents.runners[parts[2]]
        field = parts[3]
        if field == "adapter":
            return runner.adapter
        if field == "model":
            return runner.model
        if field == "tags":
            return sorted(runner.tags)
        if field == "context":
            return runner.context
        if field == "weight":
            return runner.weight
        if field == "quota":
            if runner.quota is None:
                return None
            if parts[4] == "window":
                return runner.quota.window_s
            return runner.quota.max_jobs
    if key == "agents.enabled_providers":
        return list(agents.enabled_providers)
    if key == "agents.models":
        return [_model_json(model) for model in agents.models]
    if key == "agents.tier_order":
        return list(agents.tier_order)
    if parts[1] == "tiers":
        tier = agents.tiers[parts[2]]
        if parts[3] == "pool":
            return list(tier.pool)
        if parts[3] == "models":
            return list(tier.models)
        if parts[3] == "weights":
            return dict(tier.weights)
        return tier.policy
    if parts[1] == "sizes":
        return agents.sizes[parts[2]]
    if parts[1] == "roles":
        return agents.roles[parts[2]]
    if parts[1] == "profiles":
        profile = agents.profiles[parts[2]]
        if parts[3] == "pool":
            return None if profile.pool is None else list(profile.pool)
        return profile.min_context
    if key == "agents.quota_wait_max_s":
        return agents.quota_wait_max_s
    if key == "agents.pause_after_faults":
        return agents.pause_after_faults
    if key == "agents.cooldown_s":
        return agents.cooldown_s
    raise ProjectConfigError(f"unknown setting: {key}")


def _model_json(model: ModelSpec) -> dict[str, object]:
    return {
        "provider": model.provider,
        "model": model.model,
        "tags": sorted(model.tags),
        "context": model.context,
        "weight": model.weight,
        "quota": _quota_json(model.quota),
    }


def _quota_json(quota: Quota | None) -> dict[str, int] | None:
    if quota is None:
        return None
    return {"window": quota.window_s, "max_jobs": quota.max_jobs}


def _lookup(table: Mapping[str, object], path: Sequence[str]) -> object:
    current: object = table
    for part in path:
        if not is_string_mapping(current) or part not in current:
            return _MISSING
        current = current[part]
    return current


def _origin(
    resolved: ResolvedSettings, local: Mapping[str, object], local_file: str, key: str
) -> SettingOrigin:
    if key == "dashboard.merge_users":
        dashboard = local.get("dashboard")
        if is_string_mapping(dashboard) and "merge_users" in dashboard:
            return SettingOrigin("local", local_file, None, key)
        return SettingOrigin("default", None, None, key)
    if key in resolved.origins:
        return resolved.origins[key]
    return SettingOrigin("default", None, None, key)


def _allowed(key: str) -> tuple[str, ...]:
    if key == "dashboard.merge_users":
        return ("local",)
    if key in _MACHINE_KEYS or key.startswith("agents."):
        return ("project", "global", "local")
    return ("project",)


def _writable(key: str) -> tuple[str, ...]:
    if key == "dashboard.merge_users":
        return ()
    return _allowed(key)


def _activation(key: str) -> Activation:
    if key in _PHASE_BOUNDARY or key.startswith("agents."):
        return "phase-boundary"
    if key in _NEXT_QUEUE:
        return "next-queue-run"
    return "next-command"


def _check_changes(
    resolved: ResolvedSettings, scope: Scope, changes: Mapping[str, object], *, reset: bool
) -> None:
    known = set(_known_keys(resolved))
    for key in changes:
        if key == "dashboard.merge_users":
            raise ProjectConfigError("dashboard.merge_users cannot be changed")
        if key not in known:
            raise ProjectConfigError(f"unknown setting: {key}")
        if scope not in _writable(key):
            raise ProjectConfigError(f"{key} cannot be changed in {scope} scope")
        if not reset and changes[key] is None:
            raise ProjectConfigError(f"{key} requires a value")


def _scope(scope: str) -> Scope:
    if scope == "project":
        return "project"
    if scope == "global":
        return "global"
    if scope == "local":
        return "local"
    raise ProjectConfigError(f"unknown scope: {scope}")


def _target(worktree: Path, scope: Scope) -> Path:
    if scope == "project":
        return worktree / CONFIG_PATH
    if scope == "global":
        return global_config_path()
    return local_config_path(Git(worktree).primary_checkout())


def _document(raw: bytes | None) -> TOMLDocument:
    import tomlkit

    if raw is None:
        return tomlkit.document()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ProjectConfigError("cannot decode settings file") from exc
    try:
        return tomlkit.parse(text)
    except Exception as exc:
        raise ProjectConfigError("invalid TOML in settings file") from exc


def _table_child(container: TOMLDocument | Table, key: str) -> Table | None:
    from tomlkit.items import Table

    if key not in container:
        return None
    value: object = container[key]
    if isinstance(value, Table):
        return value
    return None


def _set_key(document: TOMLDocument, key: str, value: object) -> None:
    import tomlkit

    parts = key.split(".")
    current: TOMLDocument | Table = document
    for part in parts[:-1]:
        existing = _table_child(current, part)
        if existing is None:
            table = tomlkit.table()
            current[part] = table
            current = table
        else:
            current = existing
    current[parts[-1]] = _toml_value(value)


def _delete_key(document: TOMLDocument, key: str) -> None:
    parts = key.split(".")
    stack: list[tuple[TOMLDocument | Table, str]] = []
    current: TOMLDocument | Table = document
    for part in parts[:-1]:
        nxt = _table_child(current, part)
        if nxt is None:
            return
        stack.append((current, part))
        current = nxt
    if parts[-1] in current:
        del current[parts[-1]]
    for parent, name in reversed(stack):
        child = _table_child(parent, name)
        if child is not None and len(child) == 0:
            del parent[name]
        else:
            break


def _toml_value(value: object) -> object:
    import tomlkit

    if is_string_mapping(value):
        table = tomlkit.table()
        for key, item in value.items():
            table[key] = _toml_value(item)
        return table
    if isinstance(value, dict):
        raise ProjectConfigError("settings tables must use string keys")
    if _is_object_list(value):
        array = tomlkit.array()
        for item in value:
            array.append(_toml_inline_value(item))  # pyright: ignore[reportUnknownMemberType]  # tomlkit Array inherits an untyped list.append.
        return array
    return value


def _toml_inline_value(value: object) -> object:
    import tomlkit

    if is_string_mapping(value):
        table = tomlkit.inline_table()
        for key, item in value.items():
            table[key] = _toml_inline_value(item)
        return table
    if isinstance(value, dict):
        raise ProjectConfigError("settings tables must use string keys")
    if _is_object_list(value):
        array = tomlkit.array()
        for item in value:
            array.append(_toml_inline_value(item))  # pyright: ignore[reportUnknownMemberType]  # tomlkit Array inherits an untyped list.append.
        return array
    return value


def _read_bytes(path: Path) -> bytes | None:
    if not path.exists() and not path.is_symlink():
        return None
    try:
        return path.read_bytes()
    except OSError as exc:
        raise ProjectConfigError(f"cannot read settings file: {path}") from exc


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def _redact(value: object, prefix: str) -> tuple[object, bool, tuple[str, ...]]:
    paths: list[str] = []
    redacted = _redact_value(value, prefix, paths)
    return redacted, bool(paths), tuple(paths)


def _redact_value(value: object, path: str, paths: list[str]) -> object:
    if is_string_mapping(value):
        result: dict[str, object] = {}
        for key, item in value.items():
            child = f"{path}.{key}" if path else key
            if _secret_key(key):
                result[key] = "***"
                paths.append(child)
            else:
                result[key] = _redact_value(item, child, paths)
        return result
    if _is_object_list(value):
        return [_redact_value(item, f"{path}.{index}", paths) for index, item in enumerate(value)]
    if _is_object_tuple(value):
        return [_redact_value(item, f"{path}.{index}", paths) for index, item in enumerate(value)]
    return value


def _secret_key(name: str) -> bool:
    lowered = name.lower()
    return lowered in _SECRET_NAMES or lowered.endswith(_SECRET_SUFFIXES)


def _jsonish(value: object) -> object:
    if _is_object_tuple(value):
        return [_jsonish(item) for item in value]
    if is_string_mapping(value):
        return {key: _jsonish(item) for key, item in value.items()}
    if _is_object_list(value):
        return [_jsonish(item) for item in value]
    return value


def _is_object_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _is_object_tuple(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


def _origin_json(origin: SettingOrigin) -> dict[str, object]:
    return {
        "layer": origin.layer,
        "file": origin.file,
        "commit": origin.commit,
        "key": origin.key,
    }


def parse_change_value(literal: str, key: str | None = None) -> object:
    import tomllib

    try:
        parsed = tomllib.loads(f"value = {literal}")
    except tomllib.TOMLDecodeError as exc:
        label = f" for {key}" if key else ""
        raise ProjectConfigError(f"invalid setting value{label}") from exc
    return parsed["value"]


def _sanitize_error(exc: ProjectConfigError) -> ProjectConfigError:
    message = str(exc)
    cleaned = re.sub(r", got .*$", "", message)
    cleaned = re.sub(r"(entries must be absolute \(or start with ~\)): .*$", r"\1", cleaned)
    cleaned = re.sub(r"(unknown [^:]+ plugin): .*$", r"\1", cleaned)
    cleaned = re.sub(r"(lists an unknown check): .*$", r"\1", cleaned)
    cleaned = re.sub(
        r"(\bagents(?:\.[A-Za-z0-9_-]+)*(?: names an undefined (?:runner|tier)"
        r"| lists a tier twice| is missing tiers| is missing):) .*$",
        r"\1",
        cleaned,
    )
    if cleaned == message:
        return exc
    return ProjectConfigError(cleaned)


def load_changes_file(path: Path) -> dict[str, object]:
    try:
        loaded: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProjectConfigError(f"cannot read changes file: {path}") from exc
    if not is_string_mapping(loaded):
        raise ProjectConfigError(f"changes file must be a JSON object: {path}")
    return dict(loaded)
