"""SQLite materialized records and immutable operation chains."""

from __future__ import annotations

import contextlib
import json
import sqlite3
import uuid
from collections.abc import Callable, Generator, Iterator, Sequence
from contextlib import AbstractContextManager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import get_ident

from orchestra.canon import sqlite_backup, sqlite_integrity, sqlite_query, sqlite_schema
from orchestra.canon.backend import Backend
from orchestra.canon.content import checked_content, is_content_digest
from orchestra.canon.errors import (
    ReadOnlyStoreError,
    RecordNotFoundError,
    StaleWriteError,
    StoreError,
    StoreNotInitializedError,
)
from orchestra.canon.job import inside_job, refuse_job_write
from orchestra.canon.metadata import MetadataFiles
from orchestra.canon.oplog import fold
from orchestra.canon.paths import validate_record_id, validate_record_type
from orchestra.canon.query import RecordQuery
from orchestra.canon.record import prepare_record
from orchestra.canon.revision import compute_revision, stored_revision, with_revision
from orchestra.canon.sqlite_schema import (
    CONTENT_TABLE,
    INDEXED_REFERENCE_FIELDS,
    BackupConnection,
    DbConnection,
    DbCursor,
    FunctionConnection,
)
from orchestra.canon.types import JsonObject, Record, StoredOp
from orchestra.tools.git import Git

__all__ = [
    "INDEXED_REFERENCE_FIELDS",
    "BackupConnection",
    "DbConnection",
    "DbCursor",
    "FunctionConnection",
    "SqliteBackend",
    "rotate_store_epoch",
]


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
        return sqlite_schema.tables_current(connection)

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
        sqlite_schema.install_schema(connection)

    def _stored_refs_version(self, connection: DbConnection) -> str | None:
        return sqlite_schema.stored_refs_version(connection)

    def _migrate_record_refs(self, connection: DbConnection) -> None:
        sqlite_schema.migrate_record_refs(connection)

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
                    self._refs_version = sqlite_schema.require_readable_refs_version(connection)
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
                # nosemgrep: orchestra.fail-loud-suppress -- a failed rollback must not replace the first error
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
                    # nosemgrep: orchestra.fail-loud-suppress -- a failed rollback must not replace the first error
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
        connection.execute(CONTENT_TABLE)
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
        with self._reader() as connection:
            rows = sqlite_query.derivation_rows(
                connection, eligible_types, checked_record=lambda raw: _checked_record(raw)
            )
        yield from rows

    def _select_rows(
        self, query: RecordQuery, errors: list[str] | dict[str, list[str]] | None
    ) -> Iterator[tuple[str, Record, int]]:
        with self._reader() as connection:
            rows = sqlite_query.select_rows(
                connection,
                query,
                refs_version=self._refs_version,
                checked_record=lambda raw: _checked_record(raw),
                errors=errors,
            )
        yield from rows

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
        with self.read_transaction(), self._reader() as connection:
            sqlite_integrity.check_integrity(
                connection,
                errors,
                refs_version=self._refs_version,
                iter_chains=self.iter_chains,
                has_live_record=self.record_exists,
                validate_key=self._validate_key,
                record_bucket=record_bucket,
                check_content=check_content,
            )

    def check_record_integrity(
        self, record_id: str, ops: list[StoredOp], errors: list[str]
    ) -> None:
        with self._reader() as connection:
            sqlite_integrity.check_record_integrity(
                connection,
                record_id,
                ops,
                errors,
                refs_version=self._refs_version,
                validate_key=self._validate_key,
            )

    def probe_records(self) -> None:
        with self._opening(), self._reader() as connection:
            connection.execute("SELECT record_json FROM records LIMIT 1").fetchall()

    def has_record_collection(self) -> bool:
        return self.db_path.is_file()

    def same_store(self, other: object) -> bool:
        return (
            isinstance(other, SqliteBackend) and self.db_path.resolve() == other.db_path.resolve()
        )

    def change_token(self) -> str:
        with self._reader() as connection:
            return sqlite_backup.change_token(connection)

    def history_mark(self) -> int:
        with self._reader() as connection:
            return sqlite_backup.history_mark(connection)

    def history_changed_since(self, mark: int) -> tuple[str, ...]:
        with self._reader() as connection:
            return sqlite_backup.history_changed_since(connection, mark)

    def rotate_change_epoch(self) -> None:
        with self.transaction(), self._reader() as connection:
            sqlite_backup.rotate_change_epoch(connection)

    def backup(self, keep: int = 14) -> str:
        self._require_writable()
        if self._active is not None:
            raise StoreError("cannot back up during a write transaction")
        with self._reader() as source:
            return sqlite_backup.run_backup(
                source, self.data_root, keep=keep, now=lambda: datetime.now(UTC)
            )

    def backup_due(self, max_age: timedelta) -> bool:
        return sqlite_backup.backup_due(self.data_root, max_age, now=lambda: datetime.now(UTC))


def rotate_store_epoch(backend: Backend) -> None:
    """Write a new change-token epoch on a SQLite store."""
    if not isinstance(backend, SqliteBackend):
        raise StoreError("a change epoch requires a SQLite store")
    backend.rotate_change_epoch()
