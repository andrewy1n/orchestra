"""Turso embedded-replica store: SQLite records synced with a remote primary."""

from __future__ import annotations

import importlib
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Protocol, runtime_checkable

from orchestra.canon.errors import StoreError
from orchestra.canon.job import inside_job
from orchestra.canon.remote import PENDING_SYNC_NAME, TursoRemoteConfig
from orchestra.canon.sqlite_backend import DbConnection, SqliteBackend
from orchestra.canon.types import JsonObject

_LOCKED = "database is locked"
_OPEN_WAIT_SECONDS = 10.0
_OPEN_RETRY_SECONDS = 0.1


@runtime_checkable
class SyncConnection(Protocol):
    def sync(self) -> object: ...


class ReplicaConnection(DbConnection, SyncConnection, Protocol):
    pass


TursoConnector = Callable[[Path, str, str], ReplicaConnection]


class TursoBackend(SqliteBackend):
    def __init__(
        self,
        config_root: Path,
        data_root: Path,
        remote: TursoRemoteConfig,
        *,
        read_only: bool = False,
        connector: TursoConnector | None = None,
    ) -> None:
        self._remote = remote
        self._connector: TursoConnector = connector or self._libsql_connect
        self._db_errors = (sqlite3.Error, OSError, ValueError)
        self._pending_sync = data_root / PENDING_SYNC_NAME
        if connector is None and not (read_only or inside_job()):
            self._load_libsql()
        super().__init__(config_root, data_root, read_only=read_only)

    def _load_libsql(self) -> ModuleType:
        try:
            libsql = importlib.import_module("libsql")
        except ModuleNotFoundError as exc:
            raise StoreError(
                "the Turso backend needs the libsql package; install it with `orchestra[turso]`"
            ) from exc
        error_type = getattr(libsql, "Error", None)
        if (
            isinstance(error_type, type)
            and issubclass(error_type, Exception)
            and error_type not in self._db_errors
        ):
            self._db_errors = (*self._db_errors, error_type)
        return libsql

    def _libsql_connect(self, db_path: Path, sync_url: str, auth_token: str) -> ReplicaConnection:
        libsql = self._load_libsql()
        return libsql.connect(
            str(db_path), sync_url=sync_url, auth_token=auth_token, isolation_level=None
        )

    def _open_connection(self) -> DbConnection:
        deadline = time.monotonic() + _OPEN_WAIT_SECONDS
        while True:
            try:
                return self._connector(self.db_path, self._remote.sync_url, self._remote.auth_token)
            except self._db_errors as exc:
                if _LOCKED not in str(exc) or time.monotonic() >= deadline:
                    raise StoreError(f"cannot open Turso replica {self.db_path}: {exc}") from exc
            time.sleep(_OPEN_RETRY_SECONDS)

    def _needs_initialization(self) -> bool:
        return self._pending_sync.is_file() or super()._needs_initialization()

    def has_record_collection(self) -> bool:
        return not self._pending_sync.is_file() and super().has_record_collection()

    def _initialize_database(self) -> None:
        with self._opening():
            if self._needs_initialization():
                self.data_root.mkdir(parents=True, exist_ok=True)
                # The connector can leave a database file behind even when sync fails.
                self._pending_sync.touch()
            super()._initialize_database()
            self._pending_sync.unlink(missing_ok=True)

    def _prepare_new_database(self, connection: DbConnection) -> None:
        if self._pending_sync.is_file():
            self._sync_connection(connection)

    def init(self, config: JsonObject, snapshots: dict[str, str] | None = None) -> str:
        self._require_writable()
        if self._needs_initialization():
            self._initialize_database()
        return super().init(config, snapshots)

    def _connect_reader(self) -> DbConnection:
        return self._connect_read_only()

    def _before_write_transaction(self, connection: DbConnection) -> None:
        self._sync_connection(connection)

    def _sync_connection(self, connection: DbConnection) -> None:
        if not isinstance(connection, SyncConnection):
            raise StoreError(f"cannot sync {self.db_path}: connection has no sync support")
        try:
            connection.sync()
        except self._db_errors as exc:
            raise StoreError(f"Turso sync failed for {self.db_path}: {exc}") from exc

    @property
    def remote(self) -> bool:
        return True

    def sync(self) -> bool:
        self._require_writable()
        if self._active is not None or self._read_connection.get() is not None:
            raise StoreError("cannot sync during a transaction or read snapshot")
        if self._needs_initialization():
            self._initialize_database()
        connection = self._connect()
        try:
            self._sync_connection(connection)
        finally:
            connection.close()
        return True

    def backup(self, keep: int = 14) -> str:
        self.sync()
        return super().backup(keep)
