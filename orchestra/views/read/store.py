"""Typed reads of the artifact store for the dashboard backend."""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Generator, Mapping
from dataclasses import dataclass

from orchestra.canon.check_run import readable_records
from orchestra.canon.derive import attach_derived_all
from orchestra.canon.errors import StoreError
from orchestra.canon.payload_view import payload_field_equals
from orchestra.canon.project import Project
from orchestra.canon.typed_cache import TypedRecords, use_typed_records
from orchestra.canon.types import Record
from orchestra.score.lookups import (
    PreparedRecords,
    build_prepared,
    finish_prepared,
    readable_acceptances,
    use_catalog,
)
from orchestra.score.planning.work_item import readable_work_items
from orchestra.views.read.shape import check_record_shapes


class ModelError(RuntimeError):
    pass


@dataclass(frozen=True)
class Catalog:
    key: str
    token: str
    records: list[Record]
    by_type: dict[str, list[Record]]
    skipped: frozenset[str]
    prepared: PreparedRecords
    declared_types: frozenset[str] | None


_catalog_lock = threading.Lock()
_catalog_cache: dict[str, Catalog] = {}
_pin = threading.local()


def change_token(target: Project) -> str:
    """Return the store's opaque record-change token."""
    return target.change_token()


def current_token(target: Project) -> str:
    """Return the pinned token, or read the store's change token when none is pinned."""
    pinned: str | None = getattr(_pin, "token", None)
    return pinned or change_token(target)


def pinned_catalog() -> Catalog | None:
    return getattr(_pin, "catalog", None)


@contextlib.contextmanager
def pinned_token(token: str) -> Generator[None, None, None]:
    previous_token: str | None = getattr(_pin, "token", None)
    previous_catalog = pinned_catalog()
    _pin.token = token
    if previous_catalog is not None and previous_catalog.token != token:
        _pin.catalog = None
    try:
        yield
    finally:
        _pin.token = previous_token
        _pin.catalog = previous_catalog


@contextlib.contextmanager
def pinned(catalog: Catalog) -> Generator[None, None, None]:
    previous_token: str | None = getattr(_pin, "token", None)
    previous_catalog = pinned_catalog()
    _pin.token = catalog.token
    _pin.catalog = catalog
    try:
        with use_catalog(catalog.prepared):
            yield
    finally:
        _pin.token = previous_token
        _pin.catalog = previous_catalog


def load_catalog(target: Project, token: str) -> Catalog:
    """Read the store's catalog at this token.

    Raises ModelError on a failed read and RecordShapeError on a malformed record.
    """
    key = str(target.store_path)
    with _catalog_lock:
        cached = _catalog_cache.get(key)
        if cached and cached.token == token:
            return cached
        try:
            records = target.records()
        except (StoreError, OSError, ValueError) as exc:
            raise ModelError(f"catalog read failed: {exc}") from exc
        checked = check_record_shapes(records)
        try:
            derived = target.derived(checked.usable)
        except (StoreError, OSError, ValueError) as exc:
            raise ModelError(f"catalog read failed: {exc}") from exc
        for record_id in checked.corrected:
            derived.setdefault(record_id, {})["corrected"] = True
        typed = TypedRecords()
        with use_typed_records(typed):
            rows = readable_acceptances(
                readable_work_items(readable_records(attach_derived_all(checked.usable, derived)))
            )
        prepared = build_prepared(rows, typed)
        finish_prepared(prepared)
        typed.sealed = True
        dropped = {row["id"] for row in checked.usable} - {row["id"] for row in rows}
        catalog = Catalog(
            key,
            token,
            rows,
            prepared.by_type,
            checked.skipped | dropped,
            prepared,
            _read_declared_types(target),
        )
        _catalog_cache[key] = catalog
        return catalog


def catalog_at_token(target: Project, token: str) -> Catalog:
    view = pinned_catalog()
    if view is not None and view.key == str(target.store_path) and view.token == token:
        return view
    return load_catalog(target, token)


def _catalog_view(target: Project) -> Catalog:
    view = pinned_catalog()
    if view is not None and view.key == str(target.store_path):
        return view
    return load_catalog(target, current_token(target))


def _catalog(target: Project) -> list[Record]:
    return _catalog_view(target).records


def catalog_records(target: Project) -> list[Record]:
    return _catalog(target)


def declared_record_types(target: Project) -> frozenset[str] | None:
    """Record type ids from the store's schema snapshots, or None if unreadable."""
    catalog = pinned_catalog()
    if catalog is not None and catalog.key == str(target.store_path):
        return catalog.declared_types
    return _read_declared_types(target)


def _read_declared_types(target: Project) -> frozenset[str] | None:
    try:
        return frozenset(target.schemas().types)
    except (StoreError, OSError, ValueError):
        return None


def stored_record(target: Project, record_id: str, record_type: str | None = None) -> Record:
    """Return the record as stored, without derived values. Raises StoreError."""
    return target.get(record_id, record_type)


def get_record(target: Project, record_id: str, record_type: str | None = None) -> Record:
    """Return one record with its derived values attached."""
    try:
        record = stored_record(target, record_id, record_type)
    except (StoreError, OSError, ValueError) as exc:
        label = f"get --type {record_type}" if record_type else f"get --id {record_id}"
        raise ModelError(f"{label} failed: {exc}") from exc
    view = _catalog_view(target)
    if record_id in view.skipped:
        raise ModelError(f"record {record_id} not found")
    derived = view.prepared.by_id.get(record_id)
    return derived or record


def list_records(
    target: Project,
    record_type: str | None = None,
    *,
    state: str | None = None,
    subject: str | None = None,
    payload: Mapping[str, str] | None = None,
) -> list[Record]:
    """Return catalog records, filtered by type, lifecycle state, subject prefix, and payload fields."""
    catalog = _catalog_view(target)
    rows = list(catalog.by_type.get(record_type, ())) if record_type else catalog.records
    if state:
        rows = [row for row in rows if row.get("lifecycle_state") == state]
    if subject:
        rows = [row for row in rows if (row.get("subject") or "").startswith(subject)]
    for field, expected in (payload or {}).items():
        rows = [row for row in rows if payload_field_equals(row, field, expected)]
    return rows
