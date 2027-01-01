"""`.canon/config.json`: the marker and namespace list of a store."""

from __future__ import annotations

import json
from dataclasses import dataclass

from orchestra.canon.paths import validate_namespace
from orchestra.canon.types import JsonObject, JsonValue, get_object
from orchestra.tools.errors import OrchestraError

FORMAT = "canon/1"
CONFIG_NAME = "config.json"

SettingDefault = str | int | bool | tuple[str, ...] | None


@dataclass(frozen=True)
class SettingField:
    """Static description of one settings field."""

    name: str
    value_type: str
    default: SettingDefault
    inherits: str | None
    sources: tuple[str, ...]
    description: str


CONFIG_FIELDS: tuple[SettingField, ...] = (
    SettingField(
        "format",
        "str",
        FORMAT,
        None,
        (CONFIG_NAME,),
        "Store format marker.",
    ),
    SettingField(
        "schemas",
        "table",
        None,
        None,
        (CONFIG_NAME,),
        "Pinned schema version of each namespace.",
    ),
    SettingField(
        "settings",
        "table",
        None,
        None,
        (CONFIG_NAME,),
        "Store settings object.",
    ),
    SettingField(
        "backend",
        "str",
        None,
        None,
        (CONFIG_NAME,),
        "Storage backend of the store.",
    ),
)


class ConfigError(OrchestraError):
    pass


def new_config(schemas: dict[str, str] | None = None) -> JsonObject:
    return {"format": FORMAT, "schemas": dict(schemas or {}), "settings": {}}


def validate_config(data: JsonValue) -> JsonObject:
    config = get_object({"config": data}, "config")
    if config is None:
        raise ConfigError("config.json must be a JSON object")
    format_value = config.get("format")
    if format_value != FORMAT:
        raise ConfigError(f"unsupported store format {format_value!r}; expected {FORMAT!r}")
    schemas = get_object(config, "schemas")
    if schemas is None:
        raise ConfigError("config.json schemas must be an object")
    for namespace, version in schemas.items():
        try:
            validate_namespace(namespace)
        except ValueError as exc:
            raise ConfigError(str(exc)) from exc
        if not isinstance(version, str) or not version:
            raise ConfigError(f"config.json schemas.{namespace} must be a version string")
    settings = config.get("settings", {})
    if get_object({"settings": settings}, "settings") is None:
        raise ConfigError("config.json settings must be an object")
    return config


def dump_config(config: JsonObject) -> str:
    return json.dumps(config, indent=2) + "\n"
