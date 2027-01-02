"""SQLite schema, reference-index triggers and migration for the canon store."""

from __future__ import annotations

import contextlib
import sqlite3
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from typing import Any, Protocol, runtime_checkable

from orchestra.canon.errors import StoreError, UnmigratedStoreError
from orchestra.canon.query import SCALAR_REFERENCE_FIELDS
from orchestra.canon.types import JsonValue


class DbCursor(Protocol):
    @property
    def rowcount(self) -> int: ...
    def fetchone(self) -> Any: ...  # pyright: ignore[reportExplicitAny] -- same as sqlite3.Cursor
    def fetchall(self) -> list[Any]: ...  # pyright: ignore[reportExplicitAny] -- same as sqlite3.Cursor
    def __iter__(self) -> Iterator[Any]: ...  # pyright: ignore[reportExplicitAny] -- same as sqlite3.Cursor


class DbConnection(Protocol):
    def execute(self, sql: str, parameters: Sequence[object] = (), /) -> DbCursor: ...
    def executescript(self, sql: str, /) -> object: ...
    def commit(self) -> None: ...
    def rollback(self) -> None: ...
    def close(self) -> None: ...


@runtime_checkable
class BackupConnection(Protocol):
    def backup(self, target: sqlite3.Connection, /) -> None: ...


@runtime_checkable
class FunctionConnection(DbConnection, Protocol):
    def create_function(
        self,
        name: str,
        narg: int,
        func: Callable[[str, str, str], bool],
        *,
        deterministic: bool = False,
    ) -> None: ...


_SCHEMA = """
CREATE TABLE IF NOT EXISTS ops (
    record_id TEXT NOT NULL, seq INTEGER NOT NULL, op_json TEXT NOT NULL,
    PRIMARY KEY (record_id, seq)
);
CREATE TRIGGER IF NOT EXISTS ops_no_update BEFORE UPDATE ON ops
BEGIN SELECT RAISE(ABORT, 'ops are immutable'); END;
CREATE TRIGGER IF NOT EXISTS ops_no_delete BEFORE DELETE ON ops
BEGIN SELECT RAISE(ABORT, 'ops are immutable'); END;
CREATE TABLE IF NOT EXISTS records (
    record_id TEXT PRIMARY KEY, record_type TEXT NOT NULL, subject TEXT NOT NULL,
    lifecycle_state TEXT NOT NULL, revision TEXT NOT NULL, recorded_at TEXT NOT NULL,
    payload_json TEXT NOT NULL, body TEXT NOT NULL, relationships_json TEXT NOT NULL,
    record_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS records_subject ON records(record_type, subject);
CREATE INDEX IF NOT EXISTS records_state ON records(record_type, lifecycle_state);
CREATE TABLE IF NOT EXISTS revisions (
    record_id TEXT NOT NULL, revision TEXT NOT NULL, record_json TEXT NOT NULL,
    archived INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (record_id, revision)
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
INSERT OR IGNORE INTO meta VALUES ('format', 'canon-sqlite/1');
"""

CONTENT_TABLE = """
CREATE TABLE IF NOT EXISTS content (
    digest TEXT NOT NULL PRIMARY KEY, data BLOB NOT NULL
) WITHOUT ROWID
"""

_REFS_GATE = "record_refs_schema"
# Bump this version whenever _SCHEMA changes.
_REFS_VERSION = "7"
_PRE_REPAIR_REFS_VERSION = "6"
_REPAIR_REFERENCE_FIELDS = frozenset(
    {"repair", "repairs", "repro", "cause", "duplicate_of", "recurrence_of"}
)
_PRE_CONTENT_REFS_VERSION = "4"
_CONTENT_REFERENCE_FIELDS = frozenset({"artifact_pins", "artifact", "idea"})
TREE_REFERENCE_FIELDS = (
    "informed_by",
    "contradicted_by",
    "source_reviews",
    "decisions",
    "standing_constraints",
    "constraints",
    "affects",
    "targets",
    "phases",
    "artifact_pins",
    "repairs",
)
TEXT_REFERENCE_FIELDS = (
    "area",
    "replaced_by",
    "base_adr",
    "base_constraint",
    "approval",
    "proposal",
    "reviewed_artifact",
    "artifact",
    "idea",
    "repair",
    "repro",
    "cause",
    "duplicate_of",
    "recurrence_of",
)
INDEXED_REFERENCE_FIELDS = frozenset(
    (*SCALAR_REFERENCE_FIELDS, "depends_on", *TREE_REFERENCE_FIELDS, *TEXT_REFERENCE_FIELDS)
)
RELATIONSHIPS_FIELD = "relationships"
PAYLOAD_REFERENCE_FIELDS = (*SCALAR_REFERENCE_FIELDS, "depends_on")
CHANGE_EPOCH = "change_epoch"
_CHANGE_COUNTER = "change_counter"
HISTORY_COUNTER = "history_counter"
UNMIGRATED_MESSAGE = "store is missing the record_refs schema; run `canon validate` to migrate it"


def _scalar_ref_insert(payload: str, record_id: str, field: str, source: str) -> str:
    return (
        "INSERT INTO record_refs(record_id, field, subject) "
        f"SELECT {record_id}, '{field}', json_extract({payload}, '$.{field}') "
        f"{source}"
        f"WHERE json_type({payload}, '$.{field}') = 'text' "
        f"AND json_extract({payload}, '$.{field}') != ''"
    )


def _depends_ref_insert(payload: str, record_id: str, source: str) -> str:
    return (
        "INSERT INTO record_refs(record_id, field, subject) "
        f"SELECT DISTINCT {record_id}, 'depends_on', ref_entry.value "
        f"{source}"
        f"WHERE json_type({payload}, '$.depends_on') = 'array' "
        "AND ref_entry.type = 'text' "
        "AND ref_entry.value != ''"
    )


def _tree_ref_insert(
    document: str, record_id: str, field: str, path: str, source: str, *, array_only: bool
) -> str:
    guard = f"json_type({document}, '{path}') = 'array' AND " if array_only else ""
    return (
        "INSERT OR IGNORE INTO record_refs(record_id, field, subject) "
        f"SELECT {record_id}, '{field}', node.value "
        f"{source}"
        f"WHERE {guard}node.type = 'text' AND node.value != ''"
    )


def _ref_inserts(
    payload: str, relationships: str, record_id: str, *, from_records: bool
) -> list[str]:
    prefix = "FROM records JOIN " if from_records else "FROM "
    scalar_source = "FROM records " if from_records else ""
    depends_source = f"{prefix}json_each({payload}, '$.depends_on') AS ref_entry "
    statements = [
        _scalar_ref_insert(payload, record_id, field, scalar_source)
        for field in (*SCALAR_REFERENCE_FIELDS, *TEXT_REFERENCE_FIELDS)
    ]
    statements.append(_depends_ref_insert(payload, record_id, depends_source))
    for field in TREE_REFERENCE_FIELDS:
        path = f"$.{field}"
        source = f"{prefix}json_tree({payload}, '{path}') AS node "
        statements.append(
            _tree_ref_insert(payload, record_id, field, path, source, array_only=True)
        )
    statements.append(
        _tree_ref_insert(
            relationships,
            record_id,
            RELATIONSHIPS_FIELD,
            "$",
            f"{prefix}json_tree({relationships}) AS node ",
            array_only=False,
        )
    )
    return statements


def _counter_bump() -> str:
    return (
        "UPDATE meta SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT) "
        f"WHERE key = '{_CHANGE_COUNTER}'"
    )


def _trigger_sql() -> tuple[str, str, str]:
    inserts = ";\n".join(
        _ref_inserts(
            "NEW.payload_json", "NEW.relationships_json", "NEW.record_id", from_records=False
        )
    )
    bump = _counter_bump()
    stamp = (
        "INSERT INTO record_changes(record_id, counter) "
        f"SELECT {{}}.record_id, CAST(value AS INTEGER) FROM meta WHERE key = '{_CHANGE_COUNTER}' "
        "ON CONFLICT(record_id) DO UPDATE SET counter=excluded.counter"
    )
    new_stamp = stamp.format("NEW")
    old_stamp = stamp.format("OLD")
    insert_trigger = (
        "CREATE TRIGGER records_refs_insert AFTER INSERT ON records\n"
        "BEGIN\n"
        "DELETE FROM record_refs WHERE record_id = NEW.record_id;\n"
        f"{inserts};\n"
        f"{bump};\n"
        f"{new_stamp};\n"
        "END"
    )
    update_trigger = (
        "CREATE TRIGGER records_refs_update AFTER UPDATE ON records\n"
        "BEGIN\n"
        "DELETE FROM record_refs WHERE record_id IN (OLD.record_id, NEW.record_id);\n"
        f"{inserts};\n"
        f"{bump};\n"
        f"{old_stamp};\n"
        f"{new_stamp};\n"
        "END"
    )
    delete_trigger = (
        "CREATE TRIGGER records_refs_delete AFTER DELETE ON records\n"
        "BEGIN\n"
        "DELETE FROM record_refs WHERE record_id = OLD.record_id;\n"
        f"{bump};\n"
        f"{old_stamp};\n"
        "END"
    )
    return insert_trigger, update_trigger, delete_trigger


def _texts(value: JsonValue) -> Iterator[str]:
    if isinstance(value, str):
        if value != "":
            yield value
    elif isinstance(value, list):
        for entry in value:
            yield from _texts(entry)
    elif isinstance(value, dict):
        for entry in value.values():
            yield from _texts(entry)


def _relationship_texts(relationships: Mapping[str, Sequence[JsonValue] | str] | None) -> set[str]:
    found: set[str] = set()
    for targets in (relationships or {}).values():
        if isinstance(targets, str):
            found.update(_texts(targets))
        else:
            for entry in targets:
                found.update(_texts(entry))
    return found


def _history_trigger_sql() -> tuple[str, str, str]:
    bump = (
        "UPDATE meta SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT) "
        f"WHERE key = '{HISTORY_COUNTER}'"
    )
    stamp = (
        "INSERT INTO history_changes(record_id, counter) "
        f"SELECT {{}}.record_id, CAST(value AS INTEGER) FROM meta WHERE key = '{HISTORY_COUNTER}' "
        "ON CONFLICT(record_id) DO UPDATE SET counter=excluded.counter"
    )
    return (
        "CREATE TRIGGER revisions_history_insert AFTER INSERT ON revisions\n"
        f"BEGIN\n{bump};\n{stamp.format('NEW')};\nEND",
        "CREATE TRIGGER revisions_history_update AFTER UPDATE ON revisions\n"
        f"BEGIN\n{bump};\n{stamp.format('OLD')};\n{stamp.format('NEW')};\nEND",
        "CREATE TRIGGER revisions_history_delete AFTER DELETE ON revisions\n"
        f"BEGIN\n{bump};\n{stamp.format('OLD')};\nEND",
    )


def reference_rows(
    payload: JsonValue, relationships: Mapping[str, Sequence[JsonValue] | str] | None = None
) -> set[tuple[str, str]]:
    """Return ``(field, subject)`` pairs stored for one record's payload and relationships."""
    rows: set[tuple[str, str]] = {
        (RELATIONSHIPS_FIELD, text) for text in _relationship_texts(relationships)
    }
    if not isinstance(payload, dict):
        return rows
    for field in (
        *SCALAR_REFERENCE_FIELDS,
        *TEXT_REFERENCE_FIELDS,
        "depends_on",
        *TREE_REFERENCE_FIELDS,
    ):
        value = payload.get(field)
        if field in TREE_REFERENCE_FIELDS:
            if isinstance(value, list):
                rows.update((field, text) for text in _texts(value))
        elif field == "depends_on":
            if isinstance(value, list):
                rows.update((field, entry) for entry in value if isinstance(entry, str) and entry)
        elif isinstance(value, str) and value != "":
            rows.add((field, value))
    return rows


def is_legacy_refs_version(refs_version: str | None) -> bool:
    return refs_version in (_PRE_REPAIR_REFS_VERSION, _PRE_CONTENT_REFS_VERSION)


def is_readable_refs_version(refs_version: object) -> bool:
    return refs_version in (_REFS_VERSION, _PRE_REPAIR_REFS_VERSION, _PRE_CONTENT_REFS_VERSION)


def require_readable_refs_version(connection: DbConnection) -> str:
    version = stored_refs_version(connection)
    if version is None or not is_readable_refs_version(version):
        raise UnmigratedStoreError(UNMIGRATED_MESSAGE)
    return version


def reference_is_indexed(refs_version: str | None, field: str) -> bool:
    if is_legacy_refs_version(refs_version) and field in _REPAIR_REFERENCE_FIELDS:
        return False
    return refs_version != _PRE_CONTENT_REFS_VERSION or field not in _CONTENT_REFERENCE_FIELDS


def tables_current(connection: DbConnection) -> bool:
    meta = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'"
    ).fetchone()
    return (
        meta is not None
        and connection.execute(
            "SELECT 1 FROM meta WHERE key=? AND value=?", (_REFS_GATE, _REFS_VERSION)
        ).fetchone()
        is not None
    )


def stored_refs_version(connection: DbConnection) -> str | None:
    row = connection.execute("SELECT value FROM meta WHERE key=?", (_REFS_GATE,)).fetchone()
    return None if row is None else str(row[0])


def install_schema(connection: DbConnection) -> None:
    connection.executescript(_SCHEMA)
    migrate_record_refs(connection)


def migrate_record_refs(connection: DbConnection) -> None:
    """Install the current reference and change-tracking schema.

    The DDL, backfill, epoch, and counter commit in one transaction. A migration
    starts a new epoch at counter zero so cached readers reload their baseline.
    """
    if connection.execute(
        "SELECT 1 FROM meta WHERE key=? AND value=?", (_REFS_GATE, _REFS_VERSION)
    ).fetchone():
        return
    connection.execute("BEGIN IMMEDIATE")
    try:
        if connection.execute(
            "SELECT 1 FROM meta WHERE key=? AND value=?", (_REFS_GATE, _REFS_VERSION)
        ).fetchone():
            connection.commit()
            return
        connection.execute(
            "CREATE TABLE IF NOT EXISTS record_refs ("
            "record_id TEXT NOT NULL, field TEXT NOT NULL, subject TEXT NOT NULL, "
            "PRIMARY KEY (record_id, field, subject))"
        )
        connection.execute("DELETE FROM record_refs")
        for statement in _ref_inserts(
            "records.payload_json",
            "records.relationships_json",
            "records.record_id",
            from_records=True,
        ):
            connection.execute(statement)
        connection.execute(
            "CREATE INDEX IF NOT EXISTS record_refs_field_subject ON record_refs(field, subject)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS record_refs_record_id ON record_refs(record_id)"
        )
        connection.execute("CREATE INDEX IF NOT EXISTS record_refs_subject ON record_refs(subject)")
        connection.execute(
            "CREATE TABLE IF NOT EXISTS record_changes ("
            "record_id TEXT PRIMARY KEY, counter INTEGER NOT NULL)"
        )
        connection.execute("DELETE FROM record_changes")
        connection.execute(
            "CREATE INDEX IF NOT EXISTS record_changes_counter ON record_changes(counter)"
        )
        connection.execute(
            "CREATE TABLE IF NOT EXISTS history_changes ("
            "record_id TEXT PRIMARY KEY, counter INTEGER NOT NULL)"
        )
        connection.execute("DELETE FROM history_changes")
        connection.execute(
            "CREATE INDEX IF NOT EXISTS history_changes_counter ON history_changes(counter)"
        )
        connection.execute(
            "INSERT INTO meta(key, value) VALUES (?, '0') ON CONFLICT(key) DO UPDATE SET value='0'",
            (HISTORY_COUNTER,),
        )
        for name in (
            "revisions_history_insert",
            "revisions_history_update",
            "revisions_history_delete",
        ):
            connection.execute(f"DROP TRIGGER IF EXISTS {name}")
        for statement in _history_trigger_sql():
            connection.execute(statement)
        connection.execute(
            "CREATE INDEX IF NOT EXISTS records_relationship_sources ON records(record_id) "
            "WHERE relationships_json != '{}'"
        )
        for name in (
            "records_refs_insert",
            "records_refs_update",
            "records_refs_delete",
        ):
            connection.execute(f"DROP TRIGGER IF EXISTS {name}")
        for statement in _trigger_sql():
            connection.execute(statement)
        epoch = uuid.uuid4().hex
        connection.execute(
            "INSERT INTO meta(key, value) VALUES (?, '0') ON CONFLICT(key) DO UPDATE SET value='0'",
            (_CHANGE_COUNTER,),
        )
        connection.execute(
            "INSERT INTO meta(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (CHANGE_EPOCH, epoch),
        )
        connection.execute(
            "INSERT INTO meta(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (_REFS_GATE, _REFS_VERSION),
        )
        connection.commit()
    except BaseException:
        # nosemgrep: orchestra.fail-loud-suppress -- a failed rollback must not replace the first error
        with contextlib.suppress(StoreError):
            connection.rollback()
        raise
