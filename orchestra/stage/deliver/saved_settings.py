"""Saved operational settings of one deliver phase."""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from types import MappingProxyType

from orchestra.canon.types import JsonObject, JsonValue
from orchestra.config.agent_config import AgentSettings, agent_settings_from_table
from orchestra.config.project_config import (
    DeliverSettings,
    ProjectConfig,
    ProjectConfigError,
    is_string_mapping,
    load_project_config,
    load_project_config_at_revision,
)
from orchestra.config.resolve import (
    ResolvedSettings,
    SettingOrigin,
    resolve_revision,
    resolve_worktree,
)
from orchestra.stage.deliver.progress import log_directory
from orchestra.tools.errors import OrchestraError

FORMAT = 1
SETTINGS_NAME = "settings.json"
ABSENT_DIGEST = "absent"
REFRESH_FLAG = "--refresh-settings"


class SavedSettingsError(OrchestraError, ValueError):
    """The saved operational settings cannot be used."""


@dataclass(frozen=True)
class SavedSettings:
    save_id: str
    job_timeout_s: int
    fix_retries: int
    poll_interval_s: int
    merge_timeout_s: int
    agents: AgentSettings
    agents_table: Mapping[str, object] | None
    adapter: str
    model: str | None
    origins: Mapping[str, SettingOrigin]


def settings_path(repo: Path, phase: str) -> Path:
    return log_directory(repo, phase) / SETTINGS_NAME


def digest_saved(repo: Path, phase: str) -> str:
    path = settings_path(repo, phase)
    if not path.is_file():
        return ABSENT_DIGEST
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_saved(repo: Path, phase: str) -> SavedSettings | None:
    path = settings_path(repo, phase)
    if not path.exists() and not path.is_symlink():
        return None
    try:
        raw: JsonValue = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SavedSettingsError(
            f"cannot read saved settings {path}; run with {REFRESH_FLAG}"
        ) from exc
    try:
        return _parse_saved(raw, path)
    except (SavedSettingsError, ProjectConfigError, TypeError, ValueError, KeyError) as exc:
        if isinstance(exc, SavedSettingsError):
            raise
        raise SavedSettingsError(f"invalid saved settings {path}; run with {REFRESH_FLAG}") from exc


def save_resolved(repo: Path, phase: str, resolved: ResolvedSettings) -> SavedSettings:
    payload: JsonObject = {
        "format": FORMAT,
        "save_id": uuid.uuid4().hex,
        "job_timeout_s": resolved.deliver.job_timeout_s,
        "fix_retries": resolved.deliver.fix_retries,
        "poll_interval_s": resolved.deliver.poll_interval_s,
        "merge_timeout_s": resolved.merge_timeout_s,
        "adapter": resolved.deliver.adapter,
        "model": resolved.deliver.model,
        "agents": _json_table(resolved.agents_table) if resolved.agents_table is not None else None,
        "origins": {
            key: {
                "layer": origin.layer,
                "file": origin.file,
                "commit": origin.commit,
                "key": origin.key,
            }
            for key, origin in resolved.origins.items()
        },
    }
    path = settings_path(repo, phase)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
    os.replace(temporary, path)
    loaded = load_saved(repo, phase)
    if loaded is None:
        raise SavedSettingsError(f"cannot read saved settings {path}; run with {REFRESH_FLAG}")
    return loaded


def apply_saved(project: ProjectConfig, saved: SavedSettings, source_file: str) -> ResolvedSettings:
    deliver = replace(
        project.deliver,
        job_timeout_s=saved.job_timeout_s,
        fix_retries=saved.fix_retries,
        poll_interval_s=saved.poll_interval_s,
        adapter=saved.adapter,
        model=saved.model,
    )
    applied = replace(project, deliver=deliver, merge_timeout_s=saved.merge_timeout_s)
    return ResolvedSettings(
        applied,
        saved.agents,
        MappingProxyType(dict(saved.origins)),
        saved.agents_table,
        source_file,
        None,
    )


def resolve_current(
    *,
    worktree: Path | None,
    primary: Path,
    revision: str | None,
) -> ResolvedSettings:
    if worktree is not None and worktree.is_dir():
        return resolve_worktree(worktree, primary)
    if revision is None:
        raise ProjectConfigError("cannot resolve settings without a worktree or revision")
    return resolve_revision(primary, revision)


def current_project(
    *,
    worktree: Path | None,
    primary: Path,
    revision: str | None,
) -> ProjectConfig:
    if worktree is not None and worktree.is_dir():
        return load_project_config(worktree)
    if revision is None:
        raise ProjectConfigError("cannot load project config without a worktree or revision")
    return load_project_config_at_revision(primary, revision)


def phase_settings(
    repo: Path,
    phase: str,
    *,
    worktree: Path | None,
    primary: Path,
    revision: str | None = None,
    refresh: bool = False,
) -> tuple[ResolvedSettings, bool]:
    """Return operational settings for a phase and whether they came from the saved file."""
    if not refresh:
        saved = load_saved(repo, phase)
        if saved is not None:
            project = current_project(worktree=worktree, primary=primary, revision=revision)
            return apply_saved(project, saved, str(settings_path(repo, phase))), True
    return resolve_current(worktree=worktree, primary=primary, revision=revision), False


def _parse_saved(raw: JsonValue, path: Path) -> SavedSettings:
    if not isinstance(raw, dict):
        raise SavedSettingsError(f"invalid saved settings {path}; run with {REFRESH_FLAG}")
    if raw.get("format") != FORMAT:
        raise SavedSettingsError(f"invalid saved settings {path}; run with {REFRESH_FLAG}")
    save_id = raw.get("save_id")
    adapter = raw.get("adapter")
    model = raw.get("model")
    if not isinstance(save_id, str) or not save_id:
        raise SavedSettingsError(f"invalid saved settings {path}; run with {REFRESH_FLAG}")
    if not isinstance(adapter, str) or not adapter:
        raise SavedSettingsError(f"invalid saved settings {path}; run with {REFRESH_FLAG}")
    if model is not None and (not isinstance(model, str) or not model):
        raise SavedSettingsError(f"invalid saved settings {path}; run with {REFRESH_FLAG}")
    job_timeout_s = _positive(raw.get("job_timeout_s"), path)
    poll_interval_s = _positive(raw.get("poll_interval_s"), path)
    merge_timeout_s = _positive(raw.get("merge_timeout_s"), path)
    retries = raw.get("fix_retries")
    if type(retries) is not int or retries < 0:
        raise SavedSettingsError(f"invalid saved settings {path}; run with {REFRESH_FLAG}")
    table_value = raw.get("agents")
    table: Mapping[str, object] | None
    if table_value is None:
        table = None
    elif is_string_mapping(table_value):
        table = table_value
    else:
        raise SavedSettingsError(f"invalid saved settings {path}; run with {REFRESH_FLAG}")
    deliver = DeliverSettings(
        adapter=adapter,
        model=model,
        job_timeout_s=job_timeout_s,
        fix_retries=retries,
        poll_interval_s=poll_interval_s,
    )
    agents = agent_settings_from_table(deliver, table)
    origins = _parse_origins(raw.get("origins"), path)
    return SavedSettings(
        save_id,
        job_timeout_s,
        retries,
        poll_interval_s,
        merge_timeout_s,
        agents,
        table,
        adapter,
        model,
        MappingProxyType(origins),
    )


def _positive(value: JsonValue | None, path: Path) -> int:
    if type(value) is not int or value <= 0:
        raise SavedSettingsError(f"invalid saved settings {path}; run with {REFRESH_FLAG}")
    return value


def _parse_origins(value: JsonValue | None, path: Path) -> dict[str, SettingOrigin]:
    if not isinstance(value, dict):
        raise SavedSettingsError(f"invalid saved settings {path}; run with {REFRESH_FLAG}")
    origins: dict[str, SettingOrigin] = {}
    for key, item in value.items():
        if not isinstance(item, dict):
            raise SavedSettingsError(f"invalid saved settings {path}; run with {REFRESH_FLAG}")
        layer = item.get("layer")
        file = item.get("file")
        commit = item.get("commit")
        origin_key = item.get("key")
        if layer not in ("default", "project", "global", "local", "run"):
            raise SavedSettingsError(f"invalid saved settings {path}; run with {REFRESH_FLAG}")
        if file is not None and not isinstance(file, str):
            raise SavedSettingsError(f"invalid saved settings {path}; run with {REFRESH_FLAG}")
        if commit is not None and not isinstance(commit, str):
            raise SavedSettingsError(f"invalid saved settings {path}; run with {REFRESH_FLAG}")
        if not isinstance(origin_key, str) or not origin_key:
            raise SavedSettingsError(f"invalid saved settings {path}; run with {REFRESH_FLAG}")
        origins[key] = SettingOrigin(layer, file, commit, origin_key)
    return origins


def _json_table(table: Mapping[str, object]) -> JsonObject:
    result: JsonObject = {}
    for key, value in table.items():
        result[key] = _json_value(value)
    return result


def _json_value(value: object) -> JsonValue:
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, list):
        return [_json_value(item) for item in value]  # pyright: ignore[reportUnknownArgumentType, reportUnknownVariableType]  # Saved agent lists are dynamic until each item is converted.
    if is_string_mapping(value):
        return _json_table(value)
    raise ProjectConfigError("saved agents table must contain only JSON values")
