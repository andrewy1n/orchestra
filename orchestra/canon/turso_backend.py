"""Turso embedded-replica store: SQLite records synced with a remote primary."""

from __future__ import annotations

import importlib.util
import sqlite3
import threading
from collections.abc import Callable, Generator
from contextlib import AbstractContextManager, closing, contextmanager, suppress
from contextvars import ContextVar
from pathlib import Path
from time import monotonic, sleep
from typing import Protocol, runtime_checkable

from orchestra.canon.errors import StoreError, UnmigratedStoreError
from orchestra.canon.job import inside_job
from orchestra.canon.remote import PENDING_SYNC_NAME, TursoRemoteConfig
from orchestra.canon.replica_lock import DEFAULT_WAIT, held_descriptor, replica_lock
from orchestra.canon.replica_process import (
    CALL_LIMIT,
    DOWNLOAD_LIMIT,
    ReplicaProcess,
    ReplicaProcessError,
)
from orchestra.canon.sqlite_backend import DbConnection, SqliteBackend
from orchestra.canon.types import JsonObject


@runtime_checkable
class SyncConnection(Protocol):
    def sync(self) -> object: ...


class ReplicaConnection(DbConnection, SyncConnection, Protocol):
    pass


TursoConnector = Callable[[Path, str, str], ReplicaConnection]

SYNC_ATTEMPTS = 3
SYNC_PAUSE = 1.0

_migration_allowed: ContextVar[bool] = ContextVar("migration_allowed", default=False)


@contextmanager
def allow_migration() -> Generator[None]:
    token = _migration_allowed.set(True)
    try:
        yield
    finally:
        _migration_allowed.reset(token)


class _ReplicaThread(threading.local):
    def __init__(self) -> None:
        self.active: DbConnection | None = None
        self.deadline: float | None = None


class TursoBackend(SqliteBackend):
    def __init__(
        self,
        config_root: Path,
        data_root: Path,
        remote: TursoRemoteConfig,
        *,
        read_only: bool = False,
        connector: TursoConnector | None = None,
        deadline: float | None = None,
    ) -> None:
        self._thread = _ReplicaThread()
        self._thread.deadline = monotonic() + DEFAULT_WAIT if deadline is None else deadline
        self._remote = remote
        self._connector: TursoConnector = connector or self._process_connect
        self._db_errors = (sqlite3.Error, OSError, ValueError, ReplicaProcessError)
        self._pending_sync = data_root / PENDING_SYNC_NAME
        if connector is None and not (read_only or inside_job()):
            self._require_libsql()
        try:
            super().__init__(config_root, data_root, read_only=read_only)
        finally:
            self._thread.deadline = None

    def _access(self, *, exclusive: bool) -> AbstractContextManager[None]:
        return replica_lock(self.data_root, exclusive=exclusive, deadline=self._thread.deadline)

    @property
    def _active(self) -> DbConnection | None:
        return self._thread.active

    @_active.setter
    def _active(self, connection: DbConnection | None) -> None:
        self._thread.active = connection

    def _require_libsql(self) -> None:
        if importlib.util.find_spec("libsql") is None:
            raise StoreError(
                "the Turso backend needs the libsql package; install it with `orchestra[turso]`"
            )

    def _process_connect(self, db_path: Path, sync_url: str, auth_token: str) -> ReplicaConnection:
        self._require_libsql()
        return ReplicaProcess(
            db_path,
            sync_url,
            auth_token,
            lock_descriptor=held_descriptor(self.data_root),
            first_download=self._pending_sync.is_file() or not db_path.is_file(),
            call_limit=DOWNLOAD_LIMIT if _migration_allowed.get() else CALL_LIMIT,
        )

    def _open_connection(self) -> DbConnection:
        try:
            return self._connector(self.db_path, self._remote.sync_url, self._remote.auth_token)
        except self._db_errors as exc:
            raise StoreError(f"cannot open Turso replica {self.db_path}: {exc}") from exc

    def _needs_initialization(self) -> bool:
        return self._pending_sync.is_file() or super()._needs_initialization()

    def has_record_collection(self) -> bool:
        return not self._pending_sync.is_file() and super().has_record_collection()

    def _replica_current(self) -> bool:
        if self._needs_initialization():
            return False
        with (
            self._opening(" read-only"),
            closing(
                sqlite3.connect(f"{self.db_path.resolve().as_uri()}?mode=ro", uri=True)
            ) as connection,
        ):
            return self._tables_current(connection)

    def _initialize_database(self) -> None:
        with self._opening():
            self.data_root.mkdir(parents=True, exist_ok=True)
            with self._access(exclusive=False):
                if self._replica_current():
                    return
            with self._access(exclusive=True):
                if self._replica_current():
                    return
                if self._needs_initialization():
                    # The connector can leave a database file behind even when sync fails.
                    self._pending_sync.touch()
                super()._initialize_database()
                self._pending_sync.unlink(missing_ok=True)

    def _prepare_new_database(self, connection: DbConnection) -> None:
        self._sync_connection(connection)
        if not _migration_allowed.get():
            self._refuse_migration(connection)

    def _refuse_migration(self, connection: DbConnection) -> None:
        populated = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'"
        ).fetchone()
        if populated is None or self._tables_current(connection):
            return
        self._pending_sync.unlink(missing_ok=True)
        raise UnmigratedStoreError(
            f"the shared store has index schema {self._stored_refs_version(connection)}, "
            "which this code does not write; run `canon sync --migrate` from the main branch"
        )

    def init(self, config: JsonObject, snapshots: dict[str, str] | None = None) -> str:
        self._require_writable()
        if self._needs_initialization():
            self._initialize_database()
        return super().init(config, snapshots)

    def _connect_reader(self) -> DbConnection:
        return self._connect_read_only()

    def _before_write_transaction(self, connection: DbConnection) -> None:
        self._sync_connection(connection, attempts=SYNC_ATTEMPTS)

    def _sync_connection(self, connection: DbConnection, *, attempts: int = 1) -> None:
        if not isinstance(connection, SyncConnection):
            raise StoreError(f"cannot sync {self.db_path}: connection has no sync support")
        for _ in range(attempts - 1):
            # nosemgrep: orchestra.fail-loud-suppress -- an early attempt is retried; the last attempt raises
            with suppress(*self._db_errors):
                connection.sync()
                return
            sleep(SYNC_PAUSE)
        try:
            connection.sync()
        except self._db_errors as exc:
            raise StoreError(f"Turso sync failed for {self.db_path}: {exc}") from exc

    @property
    def remote(self) -> bool:
        return True

    def sync(self, *, deadline: float | None = None) -> bool:
        self._require_writable()
        if self._active is not None or self._snapshot_connection() is not None:
            raise StoreError("cannot sync during a transaction or read snapshot")
        previous = self._thread.deadline
        self._thread.deadline = monotonic() + DEFAULT_WAIT if deadline is None else deadline
        try:
            if self._needs_initialization():
                self._initialize_database()
            with self._access(exclusive=True), closing(self._connect()) as connection:
                self._sync_connection(connection)
                if _migration_allowed.get() and not self._tables_current(connection):
                    self._install_schema(connection)
                    self._sync_connection(connection)
        finally:
            self._thread.deadline = previous
        return True

    def backup(self, keep: int = 14) -> str:
        self.sync()
        return super().backup(keep)
