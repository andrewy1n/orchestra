"""SQLite materialized records and immutable operation chains."""

from __future__ import annotations

import contextlib
import json
import sqlite3
import uuid
from collections.abc import Callable, Generator, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import get_ident
from typing import Any, Protocol, runtime_checkable

from orchestra.canon.backend import Backend
from orchestra.canon.content import checked_content, is_content_digest
from orchestra.canon.errors import (
    ReadOnlyStoreError,
    RecordNotFoundError,
    StaleWriteError,
    StoreError,
    StoreNotInitializedError,
    UnmigratedStoreError,
)
from orchestra.canon.job import inside_job, refuse_job_write
from orchestra.canon.metadata import MetadataFiles
from orchestra.canon.oplog import fold
from orchestra.canon.paths import validate_record_id, validate_record_type
from orchestra.canon.query import SCALAR_REFERENCE_FIELDS, RecordQuery, payload_value_matches
from orchestra.canon.record import prepare_record
from orchestra.canon.revision import compute_revision, stored_revision, with_revision
from orchestra.canon.types import JsonObject, JsonValue, Record, StoredOp
from orchestra.tools.git import Git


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


def _decide_write(
    current: Record | None,
    record: Record,
    expected_revision: object,
) -> tuple[str, Record, JsonObject]:
    if current is not None:
        if expected_revision is None:
            return (
                "rejected_missing_expected",
                current,
                {"conflict_revision": current.get("revision")},
            )
        if expected_revision != current.get("revision"):
            return "rejected_stale", current, {"conflict_revision": current.get("revision")}
    return "accepted", with_revision(prepare_record(record)), {}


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

_CONTENT_TABLE = """
CREATE TABLE IF NOT EXISTS content (
    digest TEXT NOT NULL PRIMARY KEY, data BLOB NOT NULL
) WITHOUT ROWID
"""


_CREATE_BATCH = 100


def _insert_rows(
    connection: DbConnection, table: str, rows: Sequence[Sequence[object]], conflict: str = ""
) -> None:
    """Insert rows in one statement, because a remote store sends each statement on its own."""
    row = f"({', '.join('?' for _ in rows[0])})"
    connection.execute(
        f"INSERT INTO {table} VALUES {', '.join(row for _ in rows)} {conflict}",
        tuple(value for values in rows for value in values),
    )


def _accepted_op(kind: str, record: Record) -> str:
    return json.dumps(
        {
            "op_id": uuid.uuid4().hex,
            "kind": kind,
            "outcome": "accepted",
            "applied_at": _applied_at(),
            "record": record,
        }
    )


def _has_content(connection: DbConnection) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='content'"
        ).fetchone()
        is not None
    )


def _lookup_content(connection: DbConnection, digest: str) -> bytes | str:
    row = None
    if _has_content(connection):
        row = connection.execute("SELECT data FROM content WHERE digest=?", (digest,)).fetchone()
    if row is None:
        return f"missing content {digest}"
    return checked_content(digest, row[0])


_REFS_GATE = "record_refs_schema"
# Bump this version whenever _SCHEMA changes.
_REFS_VERSION = "7"
_PRE_REPAIR_REFS_VERSION = "6"
_REPAIR_REFERENCE_FIELDS = frozenset(
    {"repair", "repairs", "repro", "cause", "duplicate_of", "recurrence_of"}
)
_PRE_CONTENT_REFS_VERSION = "4"
_CONTENT_REFERENCE_FIELDS = frozenset({"artifact_pins", "artifact", "idea"})
_TREE_REFERENCE_FIELDS = (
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
_TEXT_REFERENCE_FIELDS = (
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
    (*SCALAR_REFERENCE_FIELDS, "depends_on", *_TREE_REFERENCE_FIELDS, *_TEXT_REFERENCE_FIELDS)
)
_RELATIONSHIPS_FIELD = "relationships"
_PAYLOAD_REFERENCE_FIELDS = (*SCALAR_REFERENCE_FIELDS, "depends_on")
_CHANGE_EPOCH = "change_epoch"
_CHANGE_COUNTER = "change_counter"
_HISTORY_COUNTER = "history_counter"
_UNMIGRATED_MESSAGE = "store is missing the record_refs schema; run `canon validate` to migrate it"
_TOKEN_SQL = (
    "SELECT "
    "MAX(CASE WHEN key = 'change_epoch' THEN value END), "
    "MAX(CASE WHEN key = 'change_counter' THEN value END) "
    "FROM meta WHERE key IN ('change_epoch', 'change_counter')"
)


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
        for field in (*SCALAR_REFERENCE_FIELDS, *_TEXT_REFERENCE_FIELDS)
    ]
    statements.append(_depends_ref_insert(payload, record_id, depends_source))
    for field in _TREE_REFERENCE_FIELDS:
        path = f"$.{field}"
        source = f"{prefix}json_tree({payload}, '{path}') AS node "
        statements.append(
            _tree_ref_insert(payload, record_id, field, path, source, array_only=True)
        )
    statements.append(
        _tree_ref_insert(
            relationships,
            record_id,
            _RELATIONSHIPS_FIELD,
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
        f"WHERE key = '{_HISTORY_COUNTER}'"
    )
    stamp = (
        "INSERT INTO history_changes(record_id, counter) "
        f"SELECT {{}}.record_id, CAST(value AS INTEGER) FROM meta WHERE key = '{_HISTORY_COUNTER}' "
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


def _reference_rows(
    payload: JsonValue, relationships: Mapping[str, Sequence[JsonValue] | str] | None = None
) -> set[tuple[str, str]]:
    """Return ``(field, subject)`` pairs stored for one record's payload and relationships."""
    rows: set[tuple[str, str]] = {
        (_RELATIONSHIPS_FIELD, text) for text in _relationship_texts(relationships)
    }
    if not isinstance(payload, dict):
        return rows
    for field in (
        *SCALAR_REFERENCE_FIELDS,
        *_TEXT_REFERENCE_FIELDS,
        "depends_on",
        *_TREE_REFERENCE_FIELDS,
    ):
        value = payload.get(field)
        if field in _TREE_REFERENCE_FIELDS:
            if isinstance(value, list):
                rows.update((field, text) for text in _texts(value))
        elif field == "depends_on":
            if isinstance(value, list):
                rows.update((field, entry) for entry in value if isinstance(entry, str) and entry)
        elif isinstance(value, str) and value != "":
            rows.add((field, value))
    return rows


def _applied_at() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


def _decode_op(text: str, seq: int) -> StoredOp:
    op: StoredOp = json.loads(text)
    return {**op, "seq": seq}


def _checked_record(raw: str) -> Record:
    record: Record = json.loads(raw)
    if record.get("revision") != stored_revision(raw, record):
        raise StoreError(f"revision tamper detected for {record.get('id')}")
    return record


class SqliteBackend:
    @staticmethod
    def global_data_root(config_root: Path) -> Path:
        repository_root = config_root.parent
        checkout = Git(repository_root).find_primary_checkout()
        repository = repository_root if checkout is None else checkout
        return Path.home().joinpath(".canon", repository.name)

    def __init__(self, config_root: Path, data_root: Path, *, read_only: bool = False):
        self.config_root = config_root
        self.data_root = data_root
        self.read_only = read_only
        self.db_path = data_root / "canon.db"
        self._metadata = MetadataFiles(config_root)
        self._active_connection: DbConnection | None = None
        self._refs_version: str | None = None
        self._read_connection = ContextVar[tuple[int, DbConnection] | None](
            "canon_sqlite_read_connection", default=None
        )
        if self._metadata.has_config() and not self._reads_only():
            self._initialize_database()
        elif self._reads_only() and self.has_record_collection():
            with self._access(exclusive=False), contextlib.closing(self._connect_read_only()):
                pass

    _db_errors: tuple[type[Exception], ...] = (sqlite3.Error,)

    @property
    def remote(self) -> bool:
        return False

    def sync(self) -> bool:
        return False

    @property
    def _active(self) -> DbConnection | None:
        return self._active_connection

    @_active.setter
    def _active(self, connection: DbConnection | None) -> None:
        self._active_connection = connection

    def _tables_current(self, connection: DbConnection) -> bool:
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

    def _access(self, *, exclusive: bool) -> AbstractContextManager[None]:
        return contextlib.nullcontext()

    def _open_connection(self) -> DbConnection:
        return sqlite3.connect(self.db_path, timeout=10, isolation_level=None)

    def _prepare_new_database(self, connection: DbConnection) -> None:
        return None

    def _needs_initialization(self) -> bool:
        return not self.db_path.is_file()

    def _reads_only(self) -> bool:
        return self.read_only or inside_job()

    def _require_writable(self) -> None:
        refuse_job_write(self.db_path)
        if self.read_only:
            raise ReadOnlyStoreError(f"store opened read-only: {self.db_path}")

    @contextlib.contextmanager
    def _opening(self, mode: str = "") -> Generator[None, None, None]:
        try:
            yield
        except (*self._db_errors, OSError) as exc:
            raise StoreError(f"cannot open {self.db_path}{mode}: {exc}") from exc

    def _initialize_database(self) -> None:
        with self._opening():
            self.data_root.mkdir(parents=True, exist_ok=True)
            connection = self._open_connection()
            try:
                self._prepare_new_database(connection)
                connection.execute("PRAGMA busy_timeout=10000")
                connection.execute("PRAGMA journal_mode=WAL")
                connection.execute("PRAGMA synchronous=NORMAL")
                self._install_schema(connection)
            finally:
                connection.close()

    def _install_schema(self, connection: DbConnection) -> None:
        connection.executescript(_SCHEMA)
        self._migrate_record_refs(connection)

    def _stored_refs_version(self, connection: DbConnection) -> str | None:
        row = connection.execute("SELECT value FROM meta WHERE key=?", (_REFS_GATE,)).fetchone()
        return None if row is None else str(row[0])

    def _migrate_record_refs(self, connection: DbConnection) -> None:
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
                "CREATE INDEX IF NOT EXISTS record_refs_field_subject "
                "ON record_refs(field, subject)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS record_refs_record_id ON record_refs(record_id)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS record_refs_subject ON record_refs(subject)"
            )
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
                "INSERT INTO meta(key, value) VALUES (?, '0') "
                "ON CONFLICT(key) DO UPDATE SET value='0'",
                (_HISTORY_COUNTER,),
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
                "INSERT INTO meta(key, value) VALUES (?, '0') "
                "ON CONFLICT(key) DO UPDATE SET value='0'",
                (_CHANGE_COUNTER,),
            )
            connection.execute(
                "INSERT INTO meta(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (_CHANGE_EPOCH, epoch),
            )
            connection.execute(
                "INSERT INTO meta(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (_REFS_GATE, _REFS_VERSION),
            )
            connection.commit()
        except BaseException:
            with contextlib.suppress(StoreError):
                connection.rollback()
            raise

    def _connect_read_only(self) -> DbConnection:
        if not self.db_path.is_file():
            raise StoreNotInitializedError(f"store database missing: {self.db_path}")
        with self._opening(" read-only"):
            connection = sqlite3.connect(
                f"{self.db_path.resolve().as_uri()}?mode=ro",
                uri=True,
                timeout=10,
                isolation_level=None,
            )
            try:
                connection.execute("PRAGMA busy_timeout=10000")
                connection.execute("PRAGMA query_only=ON")
                connection.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchall()
                if self._refs_version is None:
                    row = connection.execute(
                        "SELECT value FROM meta WHERE key=?", (_REFS_GATE,)
                    ).fetchone()
                    if row is None or row[0] not in (
                        _REFS_VERSION,
                        _PRE_REPAIR_REFS_VERSION,
                        _PRE_CONTENT_REFS_VERSION,
                    ):
                        raise UnmigratedStoreError(_UNMIGRATED_MESSAGE)
                    self._refs_version = str(row[0])
            except BaseException:
                connection.close()
                raise
        return connection

    def _connect(self) -> DbConnection:
        if self._reads_only():
            return self._connect_read_only()
        with self._opening():
            self.data_root.mkdir(parents=True, exist_ok=True)
            connection = self._open_connection()
            try:
                connection.execute("PRAGMA busy_timeout=10000")
                connection.execute("PRAGMA journal_mode=WAL")
                connection.execute("PRAGMA synchronous=NORMAL")
            except BaseException:
                connection.close()
                raise
        return connection

    def _connect_reader(self) -> DbConnection:
        return self._connect()

    def _before_write_transaction(self, connection: DbConnection) -> None:
        return None

    def _snapshot_connection(self) -> DbConnection | None:
        snapshot = self._read_connection.get()
        if snapshot is not None and snapshot[0] == get_ident():
            return snapshot[1]
        return None

    @contextlib.contextmanager
    def _reader(self) -> Generator[DbConnection, None, None]:
        if self._active is not None:
            yield self._active
            return
        try:
            connection = self._snapshot_connection()
            if connection is not None:
                yield connection
            else:
                with (
                    self._access(exclusive=False),
                    contextlib.closing(self._connect_reader()) as connection,
                ):
                    yield connection
        except self._db_errors as exc:
            raise StoreError(f"cannot read {self.db_path}: {exc}") from exc

    @contextlib.contextmanager
    def read_transaction(self) -> Generator[None, None, None]:
        """Keep reads on one snapshot, including when already in a transaction."""
        if self._active is not None or self._snapshot_connection() is not None:
            yield
            return
        with (
            self._access(exclusive=False),
            contextlib.closing(self._connect_reader()) as connection,
        ):
            connection.execute("BEGIN")
            token = self._read_connection.set((get_ident(), connection))
            try:
                yield
            finally:
                self._read_connection.reset(token)

    @contextlib.contextmanager
    def transaction(self) -> Generator[None, None, None]:
        self._require_writable()
        if self._snapshot_connection() is not None:
            raise StoreError("cannot write inside a read snapshot")
        if self._active is not None:
            name = "nested_" + uuid.uuid4().hex
            connection = self._active
            connection.execute(f"SAVEPOINT {name}")
            try:
                yield
            except BaseException:
                with contextlib.suppress(StoreError):
                    try:
                        connection.execute(f"ROLLBACK TO {name}")
                    finally:
                        connection.execute(f"RELEASE {name}")
                raise
            else:
                connection.execute(f"RELEASE {name}")
            return
        if self._needs_initialization():
            self._initialize_database()
        with self._access(exclusive=True):
            connection = self._connect()
            try:
                self._before_write_transaction(connection)
                connection.execute("BEGIN IMMEDIATE")
                self._active = connection
                try:
                    yield
                    connection.commit()
                except BaseException:
                    with contextlib.suppress(StoreError):
                        connection.rollback()
                    raise
            except self._db_errors as exc:
                raise StoreError(f"SQLite transaction failed: {exc}") from exc
            finally:
                self._active = None
                connection.close()

    def load_config(self) -> JsonObject:
        return self._metadata.load_config()

    def has_config(self) -> bool:
        return self._metadata.has_config()

    def write_config(self, config: JsonObject) -> None:
        self._require_writable()
        self._metadata.write_config(config)

    def read_snapshot(self, namespace: str) -> str | None:
        return self._metadata.read_snapshot(namespace)

    def write_snapshot(self, namespace: str, text: str) -> None:
        self._require_writable()
        self._metadata.write_snapshot(namespace, text)

    def is_absent(self) -> bool:
        return self._metadata.is_absent()

    def init(self, config: JsonObject, snapshots: dict[str, str] | None = None) -> str:
        self._require_writable()
        if self.has_config():
            self.load_config()
            return "already_initialized"
        for namespace, text in (snapshots or {}).items():
            self.write_snapshot(namespace, text)
        self.write_config(config)
        if self._needs_initialization():
            self._initialize_database()
        return "initialized"

    @staticmethod
    def _validate_key(record_type: str, record_id: str) -> None:
        try:
            validate_record_type(record_type)
            validate_record_id(record_id)
        except ValueError as exc:
            raise StoreError(str(exc)) from exc

    def _chain(self, connection: DbConnection, record_id: str) -> list[StoredOp]:
        return [
            _decode_op(row[1], row[0])
            for row in connection.execute(
                "SELECT seq, op_json FROM ops WHERE record_id=? ORDER BY seq",
                (record_id,),
            ).fetchall()
        ]

    def _materialize(
        self, connection: DbConnection, *records: Record, archived: bool = False
    ) -> None:
        _insert_rows(
            connection,
            "records",
            [
                (
                    record["id"],
                    record["record_type"],
                    record["subject"],
                    record["lifecycle_state"],
                    record["revision"],
                    record["recorded_at"],
                    json.dumps(record.get("payload", {})),
                    record.get("body", ""),
                    json.dumps(record.get("relationships", {})),
                    json.dumps(record),
                )
                for record in records
            ],
            "ON CONFLICT(record_id) DO UPDATE SET "
            "record_type=excluded.record_type, subject=excluded.subject, "
            "lifecycle_state=excluded.lifecycle_state, revision=excluded.revision, "
            "recorded_at=excluded.recorded_at, payload_json=excluded.payload_json, "
            "body=excluded.body, relationships_json=excluded.relationships_json, "
            "record_json=excluded.record_json",
        )
        _insert_rows(
            connection,
            "revisions",
            [
                (record["id"], record["revision"], json.dumps(record), int(archived))
                for record in records
            ],
            "ON CONFLICT(record_id, revision) DO "
            + ("UPDATE SET archived=1" if archived else "NOTHING"),
        )

    def create_record(self, record: Record) -> Record:
        return self.create_records([record])[0]

    def create_records(self, records: Sequence[Record], *, archived: bool = False) -> list[Record]:
        """Create new records in one transaction. `archived` also adds them to the history."""
        for record in records:
            self._validate_key(record["record_type"], record["id"])
        stored: list[Record] = []
        with self.transaction(), self._reader() as connection:
            for start in range(0, len(records), _CREATE_BATCH):
                batch = records[start : start + _CREATE_BATCH]
                chains = self._chains(connection, [record["id"] for record in batch])
                states: list[Record] = []
                ops: list[tuple[str, int, str]] = []
                for record in batch:
                    chain = chains[record["id"]]
                    if fold(chain) is not None:
                        raise StoreError(f"record already exists: {record['id']}")
                    state = with_revision(prepare_record(record))
                    seq = chain[-1]["seq"] + 1 if chain else 1
                    states.append(state)
                    ops.append((state["id"], seq, _accepted_op("create", state)))
                _insert_rows(connection, "ops", ops)
                self._materialize(connection, *states, archived=archived)
                stored.extend(states)
        return stored

    def _chains(
        self, connection: DbConnection, record_ids: Sequence[str]
    ) -> dict[str, list[StoredOp]]:
        chains: dict[str, list[StoredOp]] = {record_id: [] for record_id in record_ids}
        rows = connection.execute(
            "SELECT record_id, seq, op_json FROM ops WHERE record_id IN "
            f"({', '.join('?' for _ in record_ids)}) ORDER BY record_id, seq",
            tuple(record_ids),
        ).fetchall()
        for record_id, seq, text in rows:
            chains[record_id].append(_decode_op(text, seq))
        return chains

    def write_record(
        self,
        record: Record,
        *,
        expected_revision: object = None,
        archive_prior: Record | None = None,
    ) -> Record:
        record_id = record["id"]
        self._validate_key(record["record_type"], record_id)
        with self.transaction(), self._reader() as connection:
            chain = self._chain(connection, record_id)
            current = fold(chain)
            outcome, state, _ = _decide_write(current, record, expected_revision)
            if outcome == "rejected_missing_expected":
                raise StoreError(f"record {record_id} exists; expected revision required")
            if outcome == "rejected_stale":
                assert current is not None
                raise StaleWriteError(
                    f"stale write for {record_id}: expected {expected_revision}, got {current['revision']}"
                )
            seq = chain[-1]["seq"] + 1 if chain else 1
            _insert_rows(connection, "ops", [(record_id, seq, _accepted_op("write", state))])
            self._materialize(connection, state)
            if archive_prior is not None and current is not None:
                self.archive_history(archive_prior)
            return state

    def _content_result(self, digest: str) -> bytes | str:
        if not is_content_digest(digest):
            return f"invalid content digest {digest!r}"
        with self.read_transaction(), self._reader() as connection:
            return _lookup_content(connection, digest)

    def read_content(self, digest: str) -> bytes:
        result = self._content_result(digest)
        if isinstance(result, str):
            raise StoreError(result)
        return result

    def content_issue(self, digest: str) -> str | None:
        result = self._content_result(digest)
        return result if isinstance(result, str) else None

    def has_content_or_references(self, record_types: tuple[str, ...]) -> bool:
        if not record_types:
            return False
        placeholders = ", ".join("?" for _ in record_types)
        with self._reader() as connection:
            if (
                connection.execute(
                    f"SELECT 1 FROM records WHERE record_type IN ({placeholders}) LIMIT 1",
                    record_types,
                ).fetchone()
                is not None
            ):
                return True
            return (
                _has_content(connection)
                and connection.execute("SELECT 1 FROM content LIMIT 1").fetchone() is not None
            )

    def write_content(self, digest: str, data: bytes) -> None:
        self._require_writable()
        result = checked_content(digest, data)
        if isinstance(result, str):
            raise StoreError(result)
        connection = self._active
        if connection is None:
            raise StoreError("content publication requires a write transaction")
        connection.execute(_CONTENT_TABLE)
        cursor = connection.execute(
            "INSERT INTO content(digest, data) VALUES (?, ?) ON CONFLICT(digest) DO NOTHING",
            (digest, data),
        )
        if cursor.rowcount == 0:
            self.read_content(digest)

    def iter_content(self) -> Iterator[tuple[str, bytes]]:
        with self.read_transaction(), self._reader() as connection:
            if not _has_content(connection):
                rows: list[tuple[object, object]] = []
            else:
                rows = connection.execute(
                    "SELECT digest, data FROM content ORDER BY digest"
                ).fetchall()
        for digest, data in rows:
            if not isinstance(digest, str):
                raise StoreError(f"invalid content digest {digest!r}")
            result = checked_content(digest, data)
            if isinstance(result, str):
                raise StoreError(result)
            yield digest, result

    def read_record(self, record_type: str, record_id: str) -> Record:
        self._validate_key(record_type, record_id)
        with self._reader() as connection:
            row = connection.execute(
                "SELECT record_json FROM records WHERE record_id=? AND record_type=?",
                (record_id, record_type),
            ).fetchone()
        if row is None:
            raise RecordNotFoundError(f"unknown record: {record_id}")
        record = json.loads(row[0])
        if record.get("revision") != compute_revision(record):
            raise StoreError(f"revision tamper detected for {record_id}")
        return record

    def iter_records(
        self, record_type: str | None = None, *, errors: list[str] | None = None
    ) -> Iterator[Record]:
        for _, record, _ in self._iter_rows(record_type, errors):
            yield record

    def iter_ordered_records(
        self, record_type: str | None = None
    ) -> Iterator[tuple[str, Record, int]]:
        yield from self._iter_rows(record_type, None)

    def write_order(self, record_id: str) -> int:
        with self._reader() as connection:
            row = connection.execute(
                "SELECT MIN(rowid) FROM ops WHERE record_id=?", (record_id,)
            ).fetchone()
        return row[0] or 0

    def deleted_since(self, counter: int) -> tuple[str, ...]:
        with self._reader() as connection:
            rows = connection.execute(
                "SELECT changes.record_id FROM record_changes AS changes "
                "LEFT JOIN records USING (record_id) "
                "WHERE changes.counter > ? AND records.record_id IS NULL",
                (counter,),
            ).fetchall()
        return tuple(str(row[0]) for row in rows)

    def _iter_rows(
        self, record_type: str | None, errors: list[str] | None
    ) -> Iterator[tuple[str, Record, int]]:
        query = RecordQuery(record_types=(record_type,) if record_type is not None else None)
        yield from self._select_rows(query, errors)

    def select_records(
        self, query: RecordQuery, *, errors: dict[str, list[str]] | None = None
    ) -> Iterator[tuple[str, Record, int]]:
        yield from self._select_rows(query, errors)

    def derivation_records(self, eligible_types: tuple[str, ...]) -> Iterator[tuple[str, Record]]:
        marks = ", ".join("?" for _ in eligible_types)
        with self._reader() as connection:
            rows = connection.execute(
                "SELECT record_id, record_json FROM records "
                f"WHERE record_type IN ({marks}) "
                "UNION ALL SELECT record_id, record_json FROM records "
                f"WHERE relationships_json != '{{}}' AND record_type NOT IN ({marks})",
                eligible_types + eligible_types,
            ).fetchall()
        for record_id, raw in rows:
            try:
                yield record_id, _checked_record(raw)
            except ValueError as exc:
                raise StoreError(str(exc)) from exc

    def _select_rows(
        self, query: RecordQuery, errors: list[str] | dict[str, list[str]] | None
    ) -> Iterator[tuple[str, Record, int]]:
        predicates: list[str] = []
        params: list[str | int] = []
        type_predicate = -1
        if query.record_types is not None:
            marks = ", ".join("?" for _ in query.record_types)
            type_predicate = len(predicates)
            predicates.append(f"records.record_type IN ({marks})")
            params.extend(query.record_types)
        if query.lifecycle_state is not None:
            predicates.append("records.lifecycle_state = ?")
            params.append(query.lifecycle_state)
        if query.changed_after is not None:
            if not 0 <= query.changed_after <= 2**63 - 1:
                raise ValueError("changed_after must be a SQLite counter value")
            predicates.append(
                "record_id IN (SELECT record_id FROM record_changes WHERE counter > ?)"
            )
            params.append(query.changed_after)
        if query.record_ids is not None:
            predicates.append("record_id IN (SELECT value FROM json_each(?))")
            params.append(json.dumps(query.record_ids))
        if query.subject is not None:
            predicates.append("records.subject = ?")
            params.append(query.subject)
        if query.payload_reference is not None:
            field, values, depth = query.payload_reference
            if (
                (field in SCALAR_REFERENCE_FIELDS and depth == 0)
                or (field == "depends_on" and depth == 1)
                or (field in _TREE_REFERENCE_FIELDS and depth == 1)
                or (field in _TEXT_REFERENCE_FIELDS and depth == 0 and all(values))
            ) and self._reference_is_indexed(field):
                predicates.append(
                    "record_id IN (SELECT record_id FROM record_refs WHERE field = ? "
                    "AND subject IN (SELECT value FROM json_each(?)))"
                )
                params.extend((field, json.dumps(values)))
            else:
                if depth:
                    exists = (
                        "EXISTS (SELECT 1 FROM json_each(records.payload_json) AS field "
                        "JOIN json_tree(CASE WHEN field.type = 'array' THEN field.value END) "
                        "AS item WHERE field.key = ? AND item.type = 'text' "
                        "AND item.value IN (SELECT value FROM json_each(?)))"
                    )
                else:
                    exists = (
                        "EXISTS (SELECT 1 FROM json_each(records.payload_json) AS field "
                        "WHERE field.key = ? AND field.type = 'text' "
                        "AND field.value IN (SELECT value FROM json_each(?)))"
                    )
                predicates.append(exists)
                params.extend((field, json.dumps(values)))
        if query.relationship_targets is not None:
            predicates.append(
                "record_id IN (SELECT record_id FROM record_refs WHERE field = ? "
                "AND subject IN (SELECT value FROM json_each(?)))"
            )
            params.extend((_RELATIONSHIPS_FIELD, json.dumps(query.relationship_targets)))
        references = list(query.references)
        payload_equalities: list[tuple[str, JsonValue]] = []
        for field, value in query.payload_equalities:
            if field in SCALAR_REFERENCE_FIELDS and isinstance(value, str) and value:
                references.append((field, value))
            else:
                payload_equalities.append((field, value))
        for field, subject in references:
            if not self._reference_is_indexed(field):
                path = f"$.{field}"
                function = "json_tree" if field in _TREE_REFERENCE_FIELDS else "json_each"
                source = (
                    f"{function}(CASE WHEN json_type(records.payload_json, ?) = 'array' "
                    "THEN json_extract(records.payload_json, ?) END)"
                    if field in _TREE_REFERENCE_FIELDS
                    else f"{function}(records.payload_json, ?)"
                )
                predicates.append(
                    f"EXISTS (SELECT 1 FROM {source} WHERE type = 'text' AND value = ?)"
                )
                params.extend(
                    (path, path, subject) if field in _TREE_REFERENCE_FIELDS else (path, subject)
                )
                continue
            predicates.append(
                "record_id IN (SELECT record_id FROM record_refs WHERE field = ? AND subject = ?)"
            )
            params.extend((field, subject))
        if query.references_subject is not None:
            marks = ", ".join("?" for _ in _PAYLOAD_REFERENCE_FIELDS)
            predicates.append(
                "record_id IN (SELECT record_id FROM record_refs "
                f"WHERE subject = ? AND field IN ({marks}))"
            )
            params.extend((query.references_subject, *_PAYLOAD_REFERENCE_FIELDS))
        if type_predicate >= 0 and any("record_refs" in predicate for predicate in predicates):
            predicates[type_predicate] = "+" + predicates[type_predicate]
        with self._reader() as connection:
            python_filter = bool(payload_equalities) and not isinstance(
                connection, FunctionConnection
            )
            if isinstance(connection, FunctionConnection) and payload_equalities:
                connection.create_function(
                    "payload_value_matches", 3, payload_value_matches, deterministic=True
                )
                for field, value in payload_equalities:
                    predicates.append("payload_value_matches(records.payload_json, ?, ?)")
                    params.extend((field, json.dumps(value)))
            rows = connection.execute(
                "SELECT records.record_json, "
                "COALESCE((SELECT MIN(rowid) FROM ops WHERE ops.record_id = records.record_id), 0), "
                "records.record_id FROM records"
                + (" WHERE " + " AND ".join(predicates) if predicates else "")
                + " ORDER BY records.record_type, records.record_id",
                params,
            ).fetchall()
        for row in rows:
            try:
                record = _checked_record(row[0])
            except (ValueError, StoreError) as exc:
                if errors is None:
                    raise StoreError(str(exc)) from exc
                bucket = errors if isinstance(errors, list) else errors.setdefault(row[2], [])
                bucket.append(str(exc))
                continue
            if python_filter and not all(
                payload_value_matches(
                    json.dumps(record.get("payload", {})), field, json.dumps(value)
                )
                for field, value in payload_equalities
            ):
                continue
            yield row[2], record, row[1]

    def list_records(
        self, record_type: str | None = None, lifecycle_state: str | None = None
    ) -> list[Record]:
        return [
            record
            for record in self.iter_records(record_type)
            if lifecycle_state is None or record.get("lifecycle_state") == lifecycle_state
        ]

    def _has_live_record(
        self, live_keys: set[tuple[str, str]], record_id: str, record_type: str
    ) -> bool:
        if (record_id, record_type) in live_keys:
            self._validate_key(record_type, record_id)
            return True
        return self.record_exists(record_type, record_id)

    def record_exists(self, record_type: str, record_id: str) -> bool:
        self._validate_key(record_type, record_id)
        with self._reader() as connection:
            return (
                connection.execute(
                    "SELECT 1 FROM records WHERE record_id=? AND record_type=?",
                    (record_id, record_type),
                ).fetchone()
                is not None
            )

    def new_id(self) -> str:
        return f"rec-{uuid.uuid4()}"

    def archive_history(self, record: Record) -> None:
        self._validate_key(record["record_type"], record["id"])
        with self.transaction(), self._reader() as connection:
            row = connection.execute(
                "SELECT record_json FROM revisions WHERE record_id=? AND revision=?",
                (record["id"], record["revision"]),
            ).fetchone()
            if row is not None and json.loads(row[0]) != record:
                raise StoreError(f"history snapshot conflict for {record['id']}")
            connection.execute(
                "INSERT INTO revisions VALUES (?, ?, ?, 1) ON CONFLICT(record_id, revision) DO UPDATE SET archived=1",
                (record["id"], record["revision"], json.dumps(record)),
            )

    def read_history(self) -> Iterator[Record]:
        with self._reader() as connection:
            rows = connection.execute(
                "SELECT record_json FROM revisions WHERE archived=1 ORDER BY record_id, revision"
            ).fetchall()
        for row in rows:
            yield json.loads(row[0])

    def history_exists(self, record_type: str, record_id: str, revision: str) -> bool:
        self._validate_key(record_type, record_id)
        with self._reader() as connection:
            row = connection.execute(
                "SELECT record_json FROM revisions WHERE record_id=? AND revision=? AND archived=1",
                (record_id, revision),
            ).fetchone()
        return row is not None and json.loads(row[0])["record_type"] == record_type

    def delete_history_snapshot(self, record_type: str, record_id: str, revision: str) -> None:
        self._validate_key(record_type, record_id)
        with self.transaction(), self._reader() as connection:
            connection.execute(
                "UPDATE revisions SET archived=0 WHERE record_id=? AND revision=?",
                (record_id, revision),
            )

    def delete_record(self, record_type: str, record_id: str) -> None:
        self._validate_key(record_type, record_id)
        with self.transaction(), self._reader() as connection:
            chain = self._chain(connection, record_id)
            if not self.record_exists(record_type, record_id):
                return
            op = {
                "op_id": uuid.uuid4().hex,
                "kind": "delete",
                "outcome": "accepted",
                "applied_at": _applied_at(),
                "record": None,
            }
            connection.execute(
                "INSERT INTO ops VALUES (?, ?, ?)",
                (record_id, chain[-1]["seq"] + 1, json.dumps(op)),
            )
            connection.execute("DELETE FROM records WHERE record_id=?", (record_id,))
            connection.execute("DELETE FROM revisions WHERE record_id=?", (record_id,))

    def read_chain(self, record_id: str) -> list[StoredOp]:
        with self._reader() as connection:
            return self._chain(connection, record_id)

    def iter_chains(self) -> Iterator[tuple[str, list[StoredOp]]]:
        with self._reader() as connection:
            chains = [
                (row[0], self._chain(connection, row[0]))
                for row in connection.execute(
                    "SELECT DISTINCT record_id FROM ops ORDER BY record_id"
                ).fetchall()
            ]
        yield from chains

    def import_op(self, record_type: str, record_id: str, op: StoredOp) -> None:
        self._validate_key(record_type, record_id)
        with self.transaction(), self._reader() as connection:
            connection.execute(
                "INSERT INTO ops VALUES (?, ?, ?)",
                (
                    record_id,
                    op["seq"],
                    json.dumps({key: value for key, value in op.items() if key != "seq"}),
                ),
            )

    def import_record(self, record: Record) -> None:
        self._validate_key(record["record_type"], record["id"])
        with self.transaction(), self._reader() as connection:
            if self.record_exists(record["record_type"], record["id"]):
                raise StoreError(f"record already exists: {record['id']}")
            self._materialize(connection, record)

    def is_empty(self) -> bool:
        with self._reader() as connection:
            tables = ["ops", "records", "revisions"]
            if _has_content(connection):
                tables.append("content")
            return not any(
                connection.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() for table in tables
            )

    def check_integrity(
        self,
        errors: list[str],
        *,
        immutability: bool = True,
        record_bucket: Callable[[str], list[str]] | None = None,
        check_content: Callable[[Record], None] | None = None,
    ) -> None:
        def bucket(record_id: str) -> list[str]:
            return errors if record_bucket is None else record_bucket(record_id)

        with self.read_transaction(), self._reader() as connection:
            for row in connection.execute("PRAGMA integrity_check").fetchall():
                if row[0] != "ok":
                    errors.append(f"SQLite integrity: {row[0]}")
            if _has_content(connection):
                for digest, data in connection.execute("SELECT digest, data FROM content"):
                    result = checked_content(digest, data)
                    if isinstance(result, str):
                        errors.append(result)
            rows = connection.execute("SELECT * FROM records").fetchall()
            records: dict[str, Record] = {}
            live_keys: set[tuple[str, str]] = set()
            for row in rows:
                record_id = row[0]
                record_type = row[1]
                if isinstance(record_id, str) and isinstance(record_type, str):
                    live_keys.add((record_id, record_type))
                record = self._materialized_record(row, bucket(record_id))
                if record is not None:
                    records[row[0]] = record
            self._append_record_ref_errors(connection, records, bucket)
            for record_id, ops in self.iter_chains():
                if check_content is not None:
                    for op in ops:
                        if (snapshot := op.get("record")) is not None:
                            check_content(snapshot)
                if fold(ops) != records.pop(record_id, None):
                    bucket(record_id).append(
                        f"{record_id}: materialized record differs from op fold"
                    )
            for record_id in records:
                bucket(record_id).append(f"{record_id}: materialized record has no op chain")
            for record_id, revision, text, archived in connection.execute(
                "SELECT * FROM revisions"
            ).fetchall():
                self._check_history_row(
                    record_id,
                    revision,
                    text,
                    archived,
                    lambda key, kind: self._has_live_record(live_keys, key, kind),
                    errors,
                    check_content,
                )

    @staticmethod
    def _check_history_row(
        record_id: str,
        revision: str,
        text: str,
        archived: int,
        has_live: Callable[[str, str], bool],
        errors: list[str],
        check_content: Callable[[Record], None] | None = None,
    ) -> None:
        try:
            snapshot: Record = json.loads(text)
            if (
                snapshot.get("id") != record_id
                or snapshot.get("revision") != revision
                or stored_revision(text, snapshot) != revision
            ):
                errors.append(f"{record_id}: history tamper detected")
            if archived and not has_live(record_id, snapshot["record_type"]):
                errors.append(f"{record_id}: history snapshot has no live record")
            if archived and check_content is not None:
                check_content(snapshot)
        except (ValueError, KeyError, TypeError) as exc:
            errors.append(f"{record_id}: malformed history snapshot: {exc}")

    @staticmethod
    def _materialized_record(row: tuple[object, ...], errors: list[str]) -> Record | None:
        record: Record | None = None
        try:
            raw = row[9]
            if not isinstance(raw, (str, bytes, bytearray)):
                raise TypeError(
                    f"the JSON object must be str, bytes or bytearray, not {type(raw).__name__}"
                )
            decoded: Record = json.loads(raw)
            record = decoded
            columns = (
                decoded["id"],
                decoded["record_type"],
                decoded["subject"],
                decoded["lifecycle_state"],
                decoded["revision"],
                decoded["recorded_at"],
                json.dumps(decoded.get("payload", {})),
                decoded.get("body", ""),
                json.dumps(decoded.get("relationships", {})),
            )
            revision = (
                stored_revision(raw, decoded) if isinstance(raw, str) else compute_revision(decoded)
            )
            if row[:9] != columns or decoded["revision"] != revision:
                errors.append(f"{row[0]}: materialized record differs from stored content")
        except (ValueError, KeyError, TypeError) as exc:
            errors.append(f"{row[0]}: malformed materialized record: {exc}")
        return record

    def check_record_integrity(
        self, record_id: str, ops: list[StoredOp], errors: list[str]
    ) -> None:
        with self._reader() as connection:
            row = connection.execute(
                "SELECT * FROM records WHERE record_id=?", (record_id,)
            ).fetchone()
            record = self._materialized_record(row, errors) if row is not None else None
            actual = {
                (field, subject)
                for field, subject in connection.execute(
                    "SELECT field, subject FROM record_refs WHERE record_id=?", (record_id,)
                ).fetchall()
            }
            history = connection.execute(
                "SELECT * FROM revisions WHERE record_id=?", (record_id,)
            ).fetchall()
        for _, revision, text, archived in history:
            self._check_history_row(
                record_id,
                revision,
                text,
                archived,
                lambda key, kind: self.record_exists(kind, key),
                errors,
            )
        expected: set[tuple[str, str]] = (
            _reference_rows(record.get("payload"), record.get("relationships"))
            if record is not None
            else set()
        )
        self._append_ref_error(record_id, expected, actual, errors)
        if ops:
            if fold(ops) != record:
                errors.append(f"{record_id}: materialized record differs from op fold")
        elif record is not None:
            errors.append(f"{record_id}: materialized record has no op chain")

    def probe_records(self) -> None:
        with self._opening(), self._reader() as connection:
            connection.execute("SELECT record_json FROM records LIMIT 1").fetchall()

    def has_record_collection(self) -> bool:
        return self.db_path.is_file()

    def same_store(self, other: object) -> bool:
        return (
            isinstance(other, SqliteBackend) and self.db_path.resolve() == other.db_path.resolve()
        )

    def _append_record_ref_errors(
        self,
        connection: DbConnection,
        records: dict[str, Record],
        bucket: Callable[[str], list[str]],
    ) -> None:
        stored: dict[str, set[tuple[str, str]]] = {}
        for record_id, field, subject in connection.execute(
            "SELECT record_id, field, subject FROM record_refs"
        ).fetchall():
            stored.setdefault(record_id, set()).add((field, subject))
        for record_id, record in records.items():
            expected = _reference_rows(record.get("payload"), record.get("relationships"))
            actual = stored.pop(record_id, set())
            self._append_ref_error(record_id, expected, actual, bucket(record_id))
        for record_id, actual in sorted(stored.items()):
            self._append_ref_error(record_id, set(), actual, bucket(record_id))

    def _reference_is_indexed(self, field: str) -> bool:
        if (
            self._refs_version in (_PRE_REPAIR_REFS_VERSION, _PRE_CONTENT_REFS_VERSION)
            and field in _REPAIR_REFERENCE_FIELDS
        ):
            return False
        return (
            self._refs_version != _PRE_CONTENT_REFS_VERSION
            or field not in _CONTENT_REFERENCE_FIELDS
        )

    def _append_ref_error(
        self,
        record_id: str,
        expected: set[tuple[str, str]],
        actual: set[tuple[str, str]],
        errors: list[str],
    ) -> None:
        if self._refs_version in (_PRE_REPAIR_REFS_VERSION, _PRE_CONTENT_REFS_VERSION):
            expected = {row for row in expected if self._reference_is_indexed(row[0])}
            actual = {row for row in actual if self._reference_is_indexed(row[0])}
        if actual != expected:
            errors.append(
                f"{record_id}: record_refs differ from payload "
                f"(missing {sorted(expected - actual)!r}, extra {sorted(actual - expected)!r})"
            )

    def change_token(self) -> str:
        with self._reader() as connection:
            row = connection.execute(_TOKEN_SQL).fetchone()
        if row is None or row[0] is None or row[1] is None:
            raise UnmigratedStoreError(_UNMIGRATED_MESSAGE)
        # Keep the opaque token at the established 64 hexadecimal characters.
        return f"{row[0]}{int(row[1]):032x}"

    def history_mark(self) -> int:
        """Return the counter of audit-history writes in the current change epoch."""
        with self._reader() as connection:
            row = connection.execute(
                "SELECT value FROM meta WHERE key = ?", (_HISTORY_COUNTER,)
            ).fetchone()
        if row is None:
            raise UnmigratedStoreError(_UNMIGRATED_MESSAGE)
        return int(row[0])

    def history_changed_since(self, mark: int) -> tuple[str, ...]:
        """Return IDs whose revision rows changed after `mark`, with or without a live record."""
        if not 0 <= mark <= 2**63 - 1:
            raise ValueError("mark must be a SQLite counter value")
        with self._reader() as connection:
            rows = connection.execute(
                "SELECT record_id FROM history_changes WHERE counter > ? ORDER BY record_id",
                (mark,),
            ).fetchall()
        return tuple(str(row[0]) for row in rows)

    def rotate_change_epoch(self) -> None:
        """Replace the change-token epoch. Import and merge call this once."""
        with self.transaction(), self._reader() as connection:
            updated = connection.execute(
                "UPDATE meta SET value=? WHERE key=?",
                (uuid.uuid4().hex, _CHANGE_EPOCH),
            ).rowcount
        if updated != 1:
            raise UnmigratedStoreError(_UNMIGRATED_MESSAGE)

    def backup(self, keep: int = 14) -> str:
        """Copy the database into the backups directory.

        Copying a backup file over the live database restores that file's change
        epoch and counter. A later write increments the counter only, so it can
        repeat a change token already seen for that epoch. ``canon import`` and
        ``canon merge`` write a new epoch; copying a backup file back does not.
        """
        self._require_writable()
        if self._active is not None:
            raise StoreError("cannot back up during a write transaction")
        if keep < 1:
            raise StoreError("backup retention must be at least 1")
        directory = self.data_root / "backups"
        directory.mkdir(parents=True, exist_ok=True)
        destination = _claim_backup_path(directory)
        try:
            with (
                self._reader() as source,
                contextlib.closing(sqlite3.connect(destination)) as target,
            ):
                if not isinstance(source, BackupConnection):
                    raise StoreError("connection has no backup support")
                source.backup(target)
        except (sqlite3.Error, OSError, StoreError) as exc:
            destination.unlink(missing_ok=True)
            raise StoreError(f"SQLite backup failed: {exc}") from exc
        _prune_backups(directory, keep)
        return str(destination)

    def backup_due(self, max_age: timedelta) -> bool:
        directory = self.data_root / "backups"
        backups = (
            [path for path in directory.iterdir() if path.is_file()] if directory.is_dir() else []
        )
        if not backups:
            return True
        newest = max(path.stat().st_mtime for path in backups)
        return datetime.now(UTC).timestamp() - newest > max_age.total_seconds()


def _backup_sequence(path: Path) -> int:
    head, separator, _rest = path.name.partition("-")
    if separator == "-" and len(head) == 8 and head.isdigit():
        return int(head)
    return 0


def _backup_rank(path: Path) -> tuple[int, str]:
    # Timestamp-only names predate the sequence prefix and sort as older than any sequenced copy.
    return (_backup_sequence(path), path.name)


def _claim_backup_path(directory: Path) -> Path:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
    sequence = 1 + max(
        (_backup_sequence(path) for path in directory.glob("*.db")),
        default=0,
    )
    candidate = directory / f"{sequence:08d}-{stamp}-{uuid.uuid4().hex}.db"
    candidate.touch(exist_ok=False)
    return candidate


def _prune_backups(directory: Path, keep: int) -> None:
    ranked = sorted(directory.glob("*.db"), key=_backup_rank, reverse=True)
    for expired in ranked[keep:]:
        expired.unlink(missing_ok=True)


def rotate_store_epoch(backend: Backend) -> None:
    """Write a new change-token epoch on a SQLite store."""
    if not isinstance(backend, SqliteBackend):
        raise StoreError("a change epoch requires a SQLite store")
    backend.rotate_change_epoch()
