"""SQLite materialized records and immutable operation chains."""

from __future__ import annotations

import contextlib
import json
import sqlite3
import uuid
from collections.abc import Generator, Iterator
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from pathlib import Path

from orchestra.canon.backend import Backend
from orchestra.canon.errors import (
    ReadOnlyStoreError,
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
from orchestra.canon.revision import compute_revision, with_revision
from orchestra.canon.types import JsonObject, JsonValue, Record, StoredOp
from orchestra.tools.git import Git


def _decide_create(current: Record | None, record: Record) -> tuple[str, Record, JsonObject]:
    if current is not None:
        return "rejected_exists", current, {"conflict_revision": current.get("revision")}
    return "accepted", with_revision(prepare_record(record)), {}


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

_REFS_GATE = "record_refs_schema"
_REFS_VERSION = "3"
_CHANGE_EPOCH = "change_epoch"
_CHANGE_COUNTER = "change_counter"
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


def _ref_inserts(payload: str, record_id: str, *, from_records: bool) -> list[str]:
    if from_records:
        scalar_source = "FROM records "
        depends_source = f"FROM records JOIN json_each({payload}, '$.depends_on') AS ref_entry "
    else:
        scalar_source = ""
        depends_source = f"FROM json_each({payload}, '$.depends_on') AS ref_entry "
    statements = [
        _scalar_ref_insert(payload, record_id, field, scalar_source)
        for field in SCALAR_REFERENCE_FIELDS
    ]
    statements.append(_depends_ref_insert(payload, record_id, depends_source))
    return statements


def _counter_bump() -> str:
    return (
        "UPDATE meta SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT) "
        f"WHERE key = '{_CHANGE_COUNTER}'"
    )


def _trigger_sql() -> tuple[str, str, str]:
    inserts = ";\n".join(_ref_inserts("NEW.payload_json", "NEW.record_id", from_records=False))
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


def _reference_rows(payload: JsonValue) -> set[tuple[str, str]]:
    """Return ``(field, subject)`` pairs stored for one payload."""
    if not isinstance(payload, dict):
        return set()
    rows: set[tuple[str, str]] = set()
    for field in SCALAR_REFERENCE_FIELDS:
        value = payload.get(field)
        if isinstance(value, str) and value != "":
            rows.add((field, value))
    depends_on = payload.get("depends_on")
    if isinstance(depends_on, list):
        for entry in depends_on:
            if isinstance(entry, str) and entry != "":
                rows.add(("depends_on", entry))
    return rows


def _applied_at() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _decode_op(text: str, seq: int) -> StoredOp:
    op: StoredOp = json.loads(text)
    return {**op, "seq": seq}


def _checked_record(raw: str) -> Record:
    record: Record = json.loads(raw)
    if record.get("revision") != compute_revision(record):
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
        self._active: sqlite3.Connection | None = None
        self._refs_ready = False
        self._read_connection = ContextVar[sqlite3.Connection | None](
            "canon_sqlite_read_connection", default=None
        )
        if self._metadata.has_config() and not self._reads_only():
            self._initialize_database()
        elif self._reads_only() and self.db_path.is_file():
            connection = self._connect_read_only()
            connection.close()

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
        except (sqlite3.Error, OSError) as exc:
            raise StoreError(f"cannot open {self.db_path}{mode}: {exc}") from exc

    def _initialize_database(self) -> None:
        with self._opening():
            self.data_root.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(self.db_path, timeout=10, isolation_level=None)
            try:
                connection.execute("PRAGMA busy_timeout=10000")
                connection.execute("PRAGMA journal_mode=WAL")
                connection.execute("PRAGMA synchronous=NORMAL")
                connection.executescript(_SCHEMA)
                self._migrate_record_refs(connection)
            finally:
                connection.close()

    def _migrate_record_refs(self, connection: sqlite3.Connection) -> None:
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
                "records.payload_json", "records.record_id", from_records=True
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
            connection.rollback()
            raise

    def _connect_read_only(self) -> sqlite3.Connection:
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
                if not self._refs_ready:
                    row = connection.execute(
                        "SELECT 1 FROM meta WHERE key=? AND value=?", (_REFS_GATE, _REFS_VERSION)
                    ).fetchone()
                    if row is None:
                        raise UnmigratedStoreError(_UNMIGRATED_MESSAGE)
                    self._refs_ready = True
            except BaseException:
                connection.close()
                raise
        return connection

    def _connect(self) -> sqlite3.Connection:
        if self._reads_only():
            return self._connect_read_only()
        with self._opening():
            self.data_root.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(self.db_path, timeout=10, isolation_level=None)
            try:
                connection.execute("PRAGMA busy_timeout=10000")
                connection.execute("PRAGMA journal_mode=WAL")
                connection.execute("PRAGMA synchronous=NORMAL")
            except BaseException:
                connection.close()
                raise
        return connection

    @contextlib.contextmanager
    def _reader(self) -> Generator[sqlite3.Connection, None, None]:
        if self._active is not None:
            yield self._active
            return
        try:
            connection = self._read_connection.get()
            if connection is not None:
                yield connection
            else:
                with contextlib.closing(self._connect()) as connection:
                    yield connection
        except sqlite3.Error as exc:
            raise StoreError(f"cannot read {self.db_path}: {exc}") from exc

    @contextlib.contextmanager
    def read_transaction(self) -> Generator[None, None, None]:
        """Keep reads on one snapshot, including when already in a transaction."""
        if self._active is not None or self._read_connection.get() is not None:
            yield
            return
        with contextlib.closing(self._connect()) as connection:
            connection.execute("BEGIN")
            token = self._read_connection.set(connection)
            try:
                yield
            finally:
                self._read_connection.reset(token)

    @contextlib.contextmanager
    def transaction(self) -> Generator[None, None, None]:
        self._require_writable()
        if self._read_connection.get() is not None:
            raise StoreError("cannot write inside a read snapshot")
        if self._active is not None:
            name = "nested_" + uuid.uuid4().hex
            connection = self._active
            connection.execute(f"SAVEPOINT {name}")
            try:
                yield
            except BaseException:
                connection.execute(f"ROLLBACK TO {name}")
                raise
            finally:
                connection.execute(f"RELEASE {name}")
            return
        if not self.db_path.is_file():
            self._initialize_database()
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            self._active = connection
            try:
                yield
                connection.commit()
            except BaseException:
                connection.rollback()
                raise
        except sqlite3.Error as exc:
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
        if not self.db_path.is_file():
            self._initialize_database()
        return "initialized"

    @staticmethod
    def _validate_key(record_type: str, record_id: str) -> None:
        try:
            validate_record_type(record_type)
            validate_record_id(record_id)
        except ValueError as exc:
            raise StoreError(str(exc)) from exc

    def _chain(self, connection: sqlite3.Connection, record_id: str) -> list[StoredOp]:
        return [
            _decode_op(row[1], row[0])
            for row in connection.execute(
                "SELECT seq, op_json FROM ops WHERE record_id=? ORDER BY seq",
                (record_id,),
            )
        ]

    def _materialize(self, connection: sqlite3.Connection, record: Record) -> None:
        connection.execute(
            "INSERT INTO records VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(record_id) DO UPDATE SET "
            "record_type=excluded.record_type, subject=excluded.subject, "
            "lifecycle_state=excluded.lifecycle_state, revision=excluded.revision, "
            "recorded_at=excluded.recorded_at, payload_json=excluded.payload_json, "
            "body=excluded.body, relationships_json=excluded.relationships_json, "
            "record_json=excluded.record_json",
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
            ),
        )
        connection.execute(
            "INSERT OR IGNORE INTO revisions(record_id, revision, record_json) VALUES (?, ?, ?)",
            (record["id"], record["revision"], json.dumps(record)),
        )

    def _write(
        self,
        record: Record,
        *,
        create: bool,
        expected_revision: object = None,
        archive_prior: Record | None = None,
    ) -> Record:
        record_id = record["id"]
        self._validate_key(record["record_type"], record_id)
        with self.transaction(), self._reader() as connection:
            chain = self._chain(connection, record_id)
            current = fold(chain)
            outcome, state, _ = (
                _decide_create(current, record)
                if create
                else _decide_write(current, record, expected_revision)
            )
            if outcome == "rejected_exists":
                raise StoreError(f"record already exists: {record_id}")
            if outcome == "rejected_missing_expected":
                raise StoreError(f"record {record_id} exists; expected revision required")
            if outcome == "rejected_stale":
                assert current is not None
                raise StaleWriteError(
                    f"stale write for {record_id}: expected {expected_revision}, got {current['revision']}"
                )
            op = {
                "op_id": uuid.uuid4().hex,
                "kind": "create" if create else "write",
                "outcome": "accepted",
                "applied_at": _applied_at(),
                "record": state,
            }
            connection.execute(
                "INSERT INTO ops VALUES (?, ?, ?)",
                (record_id, chain[-1]["seq"] + 1 if chain else 1, json.dumps(op)),
            )
            self._materialize(connection, state)
            if archive_prior is not None and current is not None:
                self.archive_history(archive_prior)
            return state

    def create_record(self, record: Record) -> Record:
        return self._write(record, create=True)

    def write_record(
        self,
        record: Record,
        *,
        expected_revision: object = None,
        archive_prior: Record | None = None,
    ) -> Record:
        return self._write(
            record,
            create=False,
            expected_revision=expected_revision,
            archive_prior=archive_prior,
        )

    def read_record(self, record_type: str, record_id: str) -> Record:
        self._validate_key(record_type, record_id)
        with self._reader() as connection:
            row = connection.execute(
                "SELECT record_json FROM records WHERE record_id=? AND record_type=?",
                (record_id, record_type),
            ).fetchone()
        if row is None:
            raise StoreError(f"unknown record: {record_id}")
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

    def select_records(self, query: RecordQuery) -> Iterator[tuple[str, Record, int]]:
        yield from self._select_rows(query, None)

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
        self, query: RecordQuery, errors: list[str] | None
    ) -> Iterator[tuple[str, Record, int]]:
        predicates: list[str] = []
        params: list[str | int] = []
        if query.record_types is not None:
            marks = ", ".join("?" for _ in query.record_types)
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
        references = list(query.references)
        payload_equalities: list[tuple[str, JsonValue]] = []
        for field, value in query.payload_equalities:
            if field in SCALAR_REFERENCE_FIELDS and isinstance(value, str) and value:
                references.append((field, value))
            else:
                payload_equalities.append((field, value))
        for field, subject in references:
            predicates.append(
                "record_id IN (SELECT record_id FROM record_refs WHERE field = ? AND subject = ?)"
            )
            params.extend((field, subject))
        if query.references_subject is not None:
            predicates.append("record_id IN (SELECT record_id FROM record_refs WHERE subject = ?)")
            params.append(query.references_subject)
        for field, value in payload_equalities:
            predicates.append("payload_value_matches(records.payload_json, ?, ?)")
            params.extend((field, json.dumps(value)))
        with self._reader() as connection:
            if payload_equalities:
                connection.create_function(
                    "payload_value_matches", 3, payload_value_matches, deterministic=True
                )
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
                errors.append(str(exc))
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
            return not any(
                connection.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
                for table in ("ops", "records", "revisions")
            )

    def check_integrity(self, errors: list[str], *, immutability: bool = True) -> None:
        with self.read_transaction(), self._reader() as connection:
            for row in connection.execute("PRAGMA integrity_check"):
                if row[0] != "ok":
                    errors.append(f"SQLite integrity: {row[0]}")
            rows = connection.execute("SELECT * FROM records").fetchall()
            records: dict[str, Record] = {}
            for row in rows:
                try:
                    record = json.loads(row[9])
                    records[row[0]] = record
                    columns = (
                        record["id"],
                        record["record_type"],
                        record["subject"],
                        record["lifecycle_state"],
                        record["revision"],
                        record["recorded_at"],
                        json.dumps(record.get("payload", {})),
                        record.get("body", ""),
                        json.dumps(record.get("relationships", {})),
                    )
                    if row[:9] != columns or record["revision"] != compute_revision(record):
                        errors.append(f"{row[0]}: materialized record differs from stored content")
                except (ValueError, KeyError, TypeError) as exc:
                    errors.append(f"{row[0]}: malformed materialized record: {exc}")
            self._append_record_ref_errors(connection, records, errors)
            for record_id, ops in self.iter_chains():
                if fold(ops) != records.pop(record_id, None):
                    errors.append(f"{record_id}: materialized record differs from op fold")
            for record_id in records:
                errors.append(f"{record_id}: materialized record has no op chain")
            for record_id, revision, text, archived in connection.execute(
                "SELECT * FROM revisions"
            ):
                try:
                    snapshot = json.loads(text)
                    if (
                        snapshot.get("id") != record_id
                        or snapshot.get("revision") != revision
                        or compute_revision(snapshot) != revision
                    ):
                        errors.append(f"{record_id}: history tamper detected")
                    if archived and not self.record_exists(snapshot["record_type"], record_id):
                        errors.append(f"{record_id}: history snapshot has no live record")
                except (ValueError, KeyError, TypeError) as exc:
                    errors.append(f"{record_id}: malformed history snapshot: {exc}")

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
        connection: sqlite3.Connection,
        records: dict[str, Record],
        errors: list[str],
    ) -> None:
        stored: dict[str, set[tuple[str, str]]] = {}
        for record_id, field, subject in connection.execute(
            "SELECT record_id, field, subject FROM record_refs"
        ):
            stored.setdefault(record_id, set()).add((field, subject))
        for record_id, record in records.items():
            expected = _reference_rows(record.get("payload"))
            actual = stored.pop(record_id, set())
            if actual != expected:
                missing = sorted(expected - actual)
                extra = sorted(actual - expected)
                errors.append(
                    f"{record_id}: record_refs differ from payload "
                    f"(missing {missing!r}, extra {extra!r})"
                )
        for record_id, actual in sorted(stored.items()):
            errors.append(
                f"{record_id}: record_refs differ from payload "
                f"(missing {[]!r}, extra {sorted(actual)!r})"
            )

    def change_token(self) -> str:
        with self._reader() as connection:
            row = connection.execute(_TOKEN_SQL).fetchone()
        if row is None or row[0] is None or row[1] is None:
            raise UnmigratedStoreError(_UNMIGRATED_MESSAGE)
        # Keep the opaque token at the established 64 hexadecimal characters.
        return f"{row[0]}{int(row[1]):032x}"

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
        return datetime.now(timezone.utc).timestamp() - newest > max_age.total_seconds()


def _backup_sequence(path: Path) -> int:
    head, separator, _rest = path.name.partition("-")
    if separator == "-" and len(head) == 8 and head.isdigit():
        return int(head)
    return 0


def _backup_rank(path: Path) -> tuple[int, str]:
    # Timestamp-only names predate the sequence prefix and sort as older than any sequenced copy.
    return (_backup_sequence(path), path.name)


def _claim_backup_path(directory: Path) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    token = uuid.uuid4().hex
    while True:
        sequence = 1 + max(
            (_backup_sequence(path) for path in directory.glob("*.db")),
            default=0,
        )
        candidate = directory / f"{sequence:08d}-{stamp}-{token}.db"
        try:
            candidate.touch(exist_ok=False)
        except FileExistsError:
            continue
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
