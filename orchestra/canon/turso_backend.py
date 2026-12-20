"""Turso embedded-replica store: SQLite records synced with a remote primary."""

from __future__ import annotations

import importlib
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Protocol, runtime_checkable

from orchestra.canon.errors import StoreError
from orchestra.canon.remote import TursoRemoteConfig
from orchestra.canon.sqlite_backend import DbConnection, SqliteBackend


@runtime_checkable
class ReplicaConnection(DbConnection, Protocol):
    def sync(self) -> object: ...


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
        self._fresh_replica = False
        super().__init__(config_root, data_root, read_only=read_only)

    def _libsql_connect(self, db_path: Path, sync_url: str, auth_token: str) -> ReplicaConnection:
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
        return libsql.connect(
            str(db_path), sync_url=sync_url, auth_token=auth_token, isolation_level=None
        )

    def _open_connection(self) -> DbConnection:
        try:
            return self._connector(self.db_path, self._remote.sync_url, self._remote.auth_token)
        except (*self._db_errors, OSError, ValueError) as exc:
            raise StoreError(f"cannot open Turso replica {self.db_path}: {exc}") from exc

    def _initialize_database(self) -> None:
        self._fresh_replica = not self.db_path.is_file()
        super()._initialize_database()

    def _prepare_new_database(self, connection: DbConnection) -> None:
        if self._fresh_replica:
            self._sync_connection(connection)
            self._fresh_replica = False

    def _connect_reader(self) -> DbConnection:
        if self.db_path.is_file():
            return self._connect_read_only()
        return self._connect()

    def _before_write_transaction(self, connection: DbConnection) -> None:
        self._sync_connection(connection)

    def _sync_connection(self, connection: DbConnection) -> None:
        if not isinstance(connection, ReplicaConnection):
            raise StoreError(f"cannot sync {self.db_path}: connection has no sync support")
        try:
            connection.sync()
        except self._db_errors as exc:
            raise StoreError(f"Turso sync failed for {self.db_path}: {exc}") from exc

    def sync(self) -> bool:
        self._require_writable()
        if self._active is not None or self._read_connection.get() is not None:
            raise StoreError("cannot sync during a transaction or read snapshot")
        if not self.db_path.is_file():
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
