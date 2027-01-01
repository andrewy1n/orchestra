"""Per-machine Turso remote configuration from ``<data_root>/remote.json``."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from orchestra.canon.config import SettingField
from orchestra.canon.errors import StoreError
from orchestra.canon.types import JsonObject, JsonValue

REMOTE_CONFIG_NAME = "remote.json"
PENDING_SYNC_NAME = ".turso-sync-pending"
DEFAULT_AUTH_TOKEN_ENV = "CANON_TURSO_AUTH_TOKEN"
REMOTE_FIELDS: tuple[SettingField, ...] = (
    SettingField(
        "backend",
        "str",
        None,
        None,
        (REMOTE_CONFIG_NAME,),
        "Remote backend name; the supported value is turso.",
    ),
    SettingField(
        "sync_url",
        "str",
        None,
        None,
        (REMOTE_CONFIG_NAME,),
        "Turso sync URL.",
    ),
    SettingField(
        "auth_token_env",
        "str",
        DEFAULT_AUTH_TOKEN_ENV,
        None,
        (REMOTE_CONFIG_NAME,),
        "Environment variable that holds the Turso auth token.",
    ),
    SettingField(
        "auth_token_file",
        "str",
        None,
        None,
        (REMOTE_CONFIG_NAME,),
        "File that holds the Turso auth token.",
    ),
)
_ALLOWED_KEYS = frozenset(field.name for field in REMOTE_FIELDS)
_ALLOWED_SCHEMES = frozenset({"libsql", "https", "http"})


@dataclass(frozen=True)
class TursoRemoteConfig:
    sync_url: str
    auth_token: str
    config_path: Path


def load_remote_config(data_root: Path, *, require_token: bool = True) -> TursoRemoteConfig | None:
    """Load and validate Turso remote settings, or return ``None`` when absent."""
    config_path = data_root / REMOTE_CONFIG_NAME
    data = _read_json_object(config_path)
    if data is None:
        pending = data_root / PENDING_SYNC_NAME
        if pending.exists() or pending.is_symlink():
            raise StoreError(
                f"missing remote config at {config_path} while Turso sync marker {pending} exists"
            )
        return None
    _reject_unknown_keys(data, config_path)
    backend = data.get("backend")
    if backend != "turso":
        raise StoreError(
            f"unknown remote backend in {config_path}: expected 'turso', got {backend!r}"
        )
    sync_url = _require_sync_url(data.get("sync_url"), config_path)
    if "auth_token_env" in data and "auth_token_file" in data:
        raise StoreError(f"{config_path} cannot set both auth_token_env and auth_token_file")
    auth_token = _resolve_auth_token(data, config_path, require_token=require_token)
    return TursoRemoteConfig(sync_url=sync_url, auth_token=auth_token, config_path=config_path)


def _read_json_object(config_path: Path) -> JsonObject | None:
    try:
        text = config_path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        if config_path.is_symlink():
            raise StoreError(f"cannot read remote config at {config_path}: {exc}") from exc
        return None
    except OSError as exc:
        raise StoreError(f"cannot read remote config at {config_path}: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise StoreError(f"malformed JSON in {config_path}: {exc}") from exc
    try:
        data: JsonValue = json.loads(text)
    except json.JSONDecodeError as exc:
        raise StoreError(f"malformed JSON in {config_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise StoreError(f"{config_path} must be a JSON object")
    return data


def _reject_unknown_keys(data: JsonObject, config_path: Path) -> None:
    unknown = sorted(key for key in data if key not in _ALLOWED_KEYS)
    if unknown:
        raise StoreError(f"{config_path} has unknown keys: {', '.join(unknown)}")


def _require_sync_url(value: JsonValue | None, config_path: Path) -> str:
    if not isinstance(value, str) or not value:
        raise StoreError(f"{config_path} sync_url must be a non-empty string")
    if any(ch.isspace() for ch in value):
        raise StoreError(f"{config_path} sync_url must not contain whitespace")
    try:
        parsed = urlparse(value)
        _ = parsed.port
    except ValueError as exc:
        raise StoreError(f"{config_path} has an invalid sync_url: {exc}") from exc
    if parsed.scheme not in _ALLOWED_SCHEMES or not parsed.hostname:
        raise StoreError(
            f"{config_path} sync_url must use libsql://, https://, or http:// with a non-empty host"
        )
    return value


def _resolve_auth_token(data: JsonObject, config_path: Path, *, require_token: bool) -> str:
    if "auth_token_file" in data:
        token_file = data["auth_token_file"]
        if not isinstance(token_file, str) or not token_file:
            raise StoreError(f"{config_path} auth_token_file must be a non-empty string")
        if not require_token:
            return ""
        return _token_from_file(token_file)
    env_name = data.get("auth_token_env", DEFAULT_AUTH_TOKEN_ENV)
    if not isinstance(env_name, str) or not env_name:
        raise StoreError(f"{config_path} auth_token_env must be a non-empty string")
    if not require_token:
        return ""
    value = os.environ.get(env_name)
    if not value:
        raise StoreError(f"missing Turso auth token from environment variable {env_name}")
    return value


def _token_from_file(token_file: str) -> str:
    try:
        path = Path(token_file).expanduser()
        token = path.read_text(encoding="utf-8").rstrip()
    except (OSError, RuntimeError, ValueError) as exc:
        raise StoreError(f"cannot read auth_token_file {token_file}: {exc}") from exc
    if not token:
        raise StoreError(f"empty Turso auth token in {path}")
    return token
