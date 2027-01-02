"""`init --schemas`, `schemas sync`, and `schemas add`."""

from __future__ import annotations

import copy
from contextlib import suppress
from pathlib import Path

from orchestra.canon.backend import Backend
from orchestra.canon.config import new_config
from orchestra.canon.errors import StoreError
from orchestra.canon.migrate import apply_steps, migration_path, version_tuple
from orchestra.canon.modules import InstalledModule, discover
from orchestra.canon.schema import SchemaError, SchemaSet, major, parse_module
from orchestra.canon.types import JsonObject, JsonValue, get_object, get_string
from orchestra.canon.validation import validate_store

_CONTENT_MARKERS = ("missing content", "content digest mismatch")


class _RollbackSync(Exception):
    pass


def _restore_schema_files(
    store: Backend, config: JsonObject, snapshots: dict[str, str | None]
) -> None:
    for namespace, text in snapshots.items():
        if text is not None:
            store.write_snapshot(namespace, text)
            continue
        root = getattr(store, "config_root", None)
        if isinstance(root, Path):
            target = root / "schemas" / f"{namespace}.json"
            if target.is_file():
                target.unlink()
    store.write_config(config)


def _need(installed: dict[str, InstalledModule], namespace: str) -> InstalledModule:
    module = installed.get(namespace)
    if module is None:
        known = sorted(installed) or "none"
        raise SchemaError(
            f"no installed package provides namespace {namespace!r} (installed: {known})"
        )
    return module


def init_store(
    store: Backend,
    namespaces: list[str],
    installed: dict[str, InstalledModule] | None = None,
) -> JsonObject:
    installed = discover() if installed is None else installed
    modules = [_need(installed, ns) for ns in namespaces]
    with store.transaction():
        if store.has_config():
            config = store.load_config()
            schemas = get_object(config, "schemas")
            if schemas is None:
                raise StoreError("store config schemas must be an object")
            missing = [ns for ns in namespaces if ns not in schemas]
            if missing:
                raise StoreError(
                    f"store already initialized without {missing}; run `canon schemas add`"
                )
            return {"status": "already_initialized", "store": str(store)}
        config = new_config({m.namespace: m.version for m in modules})
        config["backend"] = "sqlite"
        store.init(config, {m.namespace: m.text for m in modules})
    return {"status": "initialized", "store": str(store), "schemas": config["schemas"]}


def sync_store(store: Backend, installed: dict[str, InstalledModule] | None = None) -> JsonObject:
    return _run_sync(store, discover() if installed is None else installed)


def add_namespace(
    store: Backend, namespace: str, installed: dict[str, InstalledModule] | None = None
) -> JsonObject:
    return _run_sync(store, discover() if installed is None else installed, namespace)


def _run_sync(
    store: Backend, installed: dict[str, InstalledModule], namespace: str | None = None
) -> JsonObject:
    result: JsonObject | None = None
    # nosemgrep: orchestra.fail-loud-suppress -- _RollbackSync only rolls back; the result is returned
    with suppress(_RollbackSync), store.transaction():
        result = _sync_locked(store, installed, namespace)
        if result["status"] == "invalid":
            raise _RollbackSync
    assert result is not None
    return result


def _invalid_sync(errors: list[str]) -> JsonObject:
    return {
        "status": "invalid",
        "schemas": {},
        "migrated_records": 0,
        "errors": list[JsonValue](errors),
    }


def _sync_locked(
    store: Backend, installed: dict[str, InstalledModule], added_namespace: str | None
) -> JsonObject:
    original_config = store.load_config()
    config = copy.deepcopy(original_config)
    schemas = get_object(config, "schemas")
    if schemas is None:
        raise StoreError("store config schemas must be an object")
    if added_namespace is not None and added_namespace not in schemas:
        schemas[added_namespace] = _need(installed, added_namespace).version
    old_modules: dict[str, JsonObject] = {}
    saved_snapshots: dict[str, str | None] = {}
    plan: list[tuple[str, InstalledModule, JsonObject | None, list[JsonObject]]] = []
    for namespace in schemas:
        module = _need(installed, namespace)
        text = store.read_snapshot(namespace)
        saved_snapshots[namespace] = text
        snapshot = (
            parse_module(text, f"schema snapshot {namespace!r}") if text is not None else None
        )
        steps: list[JsonObject] = []
        if snapshot is not None:
            old_modules[namespace] = snapshot
            snapshot_version = get_string(snapshot, "version")
            if snapshot_version is None:
                raise SchemaError(f"{namespace}: snapshot version must be a string")
            if version_tuple(module.version) < version_tuple(snapshot_version):
                raise SchemaError(
                    f"{namespace}: installed version {module.version} is older than "
                    f"the snapshot {snapshot_version}"
                )
            if text != module.text and not (
                version_tuple(module.version) > version_tuple(snapshot_version)
            ):
                raise SchemaError(
                    f"{namespace}: module text differs from the snapshot but version "
                    f"{module.version} is not greater than {snapshot_version}; bump the version"
                )
            if major(module.version) > major(snapshot_version):
                steps = migration_path(
                    module.module, major(snapshot_version), major(module.version)
                )
        plan.append((namespace, module, snapshot, steps))
    content_errors = [
        error
        for error in validate_store(SchemaSet(old_modules), backend=store)
        if any(marker in error for marker in _CONTENT_MARKERS)
    ]
    if content_errors:
        return _invalid_sync(content_errors)

    report: JsonObject = {}
    migrated = 0
    for namespace, module, snapshot, steps in plan:
        if steps:
            migrated += apply_steps(store, steps, module.module)
        if snapshot is None:
            action = "copied"
        elif steps:
            action = "migrated"
        elif saved_snapshots[namespace] != module.text:
            action = "updated"
        else:
            action = "unchanged"
        report[namespace] = {
            "from": snapshot["version"] if snapshot else None,
            "to": module.version,
            "action": action,
        }
        schemas[namespace] = module.version

    proposed = SchemaSet({namespace: module.module for namespace, module, _, _ in plan})
    errors = validate_store(proposed, backend=store, immutability=not migrated)
    if errors:
        return _invalid_sync(errors)
    try:
        for namespace, module, _, _ in plan:
            if saved_snapshots[namespace] != module.text:
                store.write_snapshot(namespace, module.text)
        store.write_config(config)
    except BaseException:
        _restore_schema_files(store, original_config, saved_snapshots)
        raise
    return {"status": "synced", "schemas": report, "migrated_records": migrated, "errors": []}
