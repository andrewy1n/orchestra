"""Per-machine Turso remote configuration from ``<data_root>/remote.json``."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from orchestra.canon.errors import StoreError
from orchestra.canon.types import JsonObject, JsonValue

REMOTE_CONFIG_NAME = "remote.json"
DEFAULT_AUTH_TOKEN_ENV = "CANON_TURSO_AUTH_TOKEN"
_ALLOWED_KEYS = frozenset({"backend", "sync_url", "auth_token_env", "auth_token_file"})
_ALLOWED_SCHEMES = frozenset({"libsql", "https", "http"})


@dataclass(frozen=True)
class TursoRemoteConfig:
    sync_url: str
    auth_token: str
    config_path: Path


def load_remote_config(data_root: Path, *, require_token: bool = True) -> TursoRemoteConfig | None:
    """Load and validate Turso remote settings, or return ``None`` when absent."""
    config_path = data_root / REMOTE_CONFIG_NAME
    if not config_path.exists():
        return None
    data = _read_json_object(config_path)
    _reject_unknown_keys(data, config_path)
    backend = data.get("backend")
    if backend != "turso":
        raise StoreError(
            f"unknown remote backend in {config_path}: expected 'turso', got {backend!r}"
        )
    sync_url = _require_sync_url(data.get("sync_url"), config_path)
    token_env = data.get("auth_token_env")
    token_file = data.get("auth_token_file")
    if token_env is not None and token_file is not None:
        raise StoreError(f"{config_path} cannot set both auth_token_env and auth_token_file")
    auth_token = _resolve_auth_token(
        config_path,
        token_env=token_env,
        token_file=token_file,
        require_token=require_token,
    )
    return TursoRemoteConfig(sync_url=sync_url, auth_token=auth_token, config_path=config_path)


def _read_json_object(config_path: Path) -> JsonObject:
    try:
        text = config_path.read_text(encoding="utf-8")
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
    parsed = urlparse(value)
    if parsed.scheme not in _ALLOWED_SCHEMES or not parsed.hostname:
        raise StoreError(
            f"{config_path} sync_url must use libsql://, https://, or http:// with a non-empty host"
        )
    return value


def _resolve_auth_token(
    config_path: Path,
    *,
    token_env: JsonValue | None,
    token_file: JsonValue | None,
    require_token: bool,
) -> str:
    if token_file is not None:
        return _token_from_file(config_path, token_file, require_token=require_token)
    env_name = DEFAULT_AUTH_TOKEN_ENV if token_env is None else token_env
    if not isinstance(env_name, str) or not env_name:
        raise StoreError(f"{config_path} auth_token_env must be a non-empty string")
    value = os.environ.get(env_name)
    if value is None or value == "":
        if require_token:
            raise StoreError(f"missing Turso auth token from environment variable {env_name}")
        return ""
    return value


def _token_from_file(config_path: Path, token_file: JsonValue, *, require_token: bool) -> str:
    if not isinstance(token_file, str) or not token_file:
        raise StoreError(f"{config_path} auth_token_file must be a non-empty string")
    path = Path(token_file).expanduser()
    try:
        token = path.read_text(encoding="utf-8").rstrip()
    except OSError as exc:
        raise StoreError(f"cannot read auth_token_file {path}: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise StoreError(f"cannot read auth_token_file {path}: {exc}") from exc
    if token == "":
        if require_token:
            raise StoreError(f"empty Turso auth token in {path}")
        return ""
    return token
