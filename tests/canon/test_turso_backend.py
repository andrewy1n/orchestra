"""TursoBackend embedded-replica contract, driven through a replaced connector."""

from __future__ import annotations

import json
import sqlite3
import sys
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from contextvars import copy_context
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from orchestra.canon import turso_backend
from orchestra.canon.backend import open_backend
from orchestra.canon.config import new_config
from orchestra.canon.errors import (
    JobWriteError,
    ReadOnlyStoreError,
    StoreError,
    UnmigratedStoreError,
)
from orchestra.canon.project import Project
from orchestra.canon.query import RecordQuery
from orchestra.canon.remote import PENDING_SYNC_NAME
from orchestra.canon.replica_process import ReplicaProcessError
from orchestra.canon.sqlite_backend import SqliteBackend
from orchestra.canon.turso_backend import TursoBackend, allow_migration
from orchestra.canon.types import JsonValue, Record

if TYPE_CHECKING:
    from conftest import Cli

TOKEN_ENV = "CANON_TURSO_AUTH_TOKEN"


class FakeLibsqlError(ReplicaProcessError):
    pass


class FakeCursor:
    """The native libsql cursor supports fetching rows without cursor iteration."""

    def __init__(self, cursor: sqlite3.Cursor) -> None:
        self._cursor = cursor
        self.rowcount = cursor.rowcount

    def fetchone(self) -> tuple[object, ...] | None:
        return self._cursor.fetchone()

    def fetchall(self) -> list[tuple[object, ...]]:
        return self._cursor.fetchall()


class FakeReplica:
    """A libsql-like connection over SQLite that has no ``create_function``."""

    def __init__(self, path: str, world: FakeWorld) -> None:
        self._inner = sqlite3.connect(path, timeout=10, isolation_level=None)
        self._world = world

    def execute(self, sql: str, parameters: tuple[object, ...] = (), /) -> FakeCursor:
        self._world.statements.append(sql.strip().split("\n", 1)[0][:40])
        return FakeCursor(self._inner.execute(sql, parameters))

    def executescript(self, sql: str, /) -> object:
        self._world.statements.append("SCRIPT")
        return self._inner.executescript(sql)

    def commit(self) -> None:
        if self._world.fail_commit:
            raise FakeLibsqlError("remote write rejected")
        self._inner.commit()

    def rollback(self) -> None:
        self._world.rollbacks += 1
        self._inner.rollback()

    def close(self) -> None:
        self._inner.close()

    def sync(self) -> None:
        self._world.statements.append("sync")
        self._world.syncs += 1
        if self._world.on_sync is not None:
            hook, self._world.on_sync = self._world.on_sync, None
            hook()
        error = self._world.sync_error
        if error is not None and self._world.sync_failures != 0:
            if self._world.sync_failures is not None:
                self._world.sync_failures -= 1
            raise error


class FakeWorld:
    def __init__(self) -> None:
        self.statements: list[str] = []
        self.syncs = 0
        self.rollbacks = 0
        self.connects: list[dict[str, object]] = []
        self.sync_error: Exception | None = None
        self.sync_failures: int | None = None
        self.pauses: list[float] = []
        self.fail_commit = False
        self.on_sync: Callable[[], None] | None = None
        self.connect_error: Exception | None = None

    def connect(self, path: Path, sync_url: str, auth_token: str) -> FakeReplica:
        self.connects.append({"path": str(path), "sync_url": sync_url, "auth_token": auth_token})
        if self.connect_error is not None:
            raise self.connect_error
        return FakeReplica(str(path), self)


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> FakeWorld:
    fake = FakeWorld()

    def connect(_backend: TursoBackend, path: Path, sync_url: str, auth_token: str) -> FakeReplica:
        return fake.connect(path, sync_url, auth_token)

    monkeypatch.setattr(TursoBackend, "_process_connect", connect)
    monkeypatch.setattr(turso_backend, "sleep", fake.pauses.append)
    monkeypatch.setenv(TOKEN_ENV, "secret-token")
    monkeypatch.delenv("ORCHESTRA_JOB", raising=False)
    return fake


@pytest.fixture
def store(tmp_path: Path) -> Path:
    root = tmp_path / "store"
    root.mkdir()
    (root / "remote.json").write_text(
        json.dumps({"backend": "turso", "sync_url": "libsql://example.turso.io"}),
        encoding="utf-8",
    )
    return root


def _record(label: str, **payload: JsonValue) -> Record:
    return {
        "id": f"rec-{uuid.uuid5(uuid.NAMESPACE_URL, label)}",
        "record_type": "contract:setting",
        "subject": label,
        "payload": {"title": label, **payload},
        "lifecycle_state": "active",
        "relationships": {},
        "recorded_at": "2026-01-01T00:00:00+00:00",
        "body": "",
        "revision": "sha256:pending",
    }


def _opened(store: Path, *, read_only: bool = False) -> TursoBackend:
    backend = open_backend(store, read_only=read_only)
    assert isinstance(backend, TursoBackend)
    return backend


def _initialized(store: Path) -> TursoBackend:
    backend = _opened(store)
    backend.init(new_config({"contract": "0.1.0"}), {})
    return _opened(store)


def _matching(backend: TursoBackend, title: str) -> list[str]:
    query = RecordQuery(payload_equalities=(("title", title),))
    return [record_id for record_id, _, _ in backend.select_records(query)]


def test_turso_configured_without_libsql_raises_store_error(
    store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "libsql", None)
    monkeypatch.setenv(TOKEN_ENV, "secret-token")
    monkeypatch.delenv("ORCHESTRA_JOB", raising=False)
    with pytest.raises(StoreError, match=r"orchestra\[turso\]"):
        open_backend(store)
    assert {path.name for path in store.iterdir()} == {"remote.json"}


def test_turso_initial_sync_retries_before_ddl(store: Path, world: FakeWorld) -> None:
    config = new_config({"contract": "0.1.0"})
    backend = _opened(store)
    world.sync_error = OSError("net down")

    with pytest.raises(StoreError, match="sync failed"):
        backend.init(config)
    assert (store / "canon.db").exists()
    assert not backend.has_config()
    assert world.statements == ["sync"]

    world.sync_error = None
    assert _opened(store).init(config) == "initialized"
    assert world.statements[:2] == ["sync", "sync"]
    assert "SCRIPT" in world.statements


def test_a_batch_of_creates_sends_as_many_statements_as_one_create(
    store: Path, world: FakeWorld
) -> None:
    backend = _initialized(store)

    world.statements.clear()
    backend.create_records([_record("one")], archived=True)
    one = [line for line in world.statements if line[:6] in ("INSERT", "SELECT")]
    world.statements.clear()
    backend.create_records([_record(f"many-{number}") for number in range(40)], archived=True)
    many = [line for line in world.statements if line[:6] in ("INSERT", "SELECT")]

    assert len(one) == len(many) == 4
    assert world.statements.count("sync") == 1


@pytest.mark.parametrize("message", ["database is locked", "invalid token"])
def test_turso_connect_errors_are_not_retried(store: Path, world: FakeWorld, message: str) -> None:
    backend = _initialized(store)
    world.connects.clear()
    world.connect_error = FakeLibsqlError(message)

    with pytest.raises(StoreError, match=f"cannot open Turso replica .*{message}"):
        backend.create_record(_record("alpha"))
    assert len(world.connects) == 1


def _set_refs_version(store: Path, version: str) -> None:
    with sqlite3.connect(store / "canon.db") as connection:
        connection.execute("UPDATE meta SET value=? WHERE key='record_refs_schema'", (version,))


def _refs_version(store: Path) -> str:
    with sqlite3.connect(store / "canon.db") as connection:
        row = connection.execute("SELECT value FROM meta WHERE key='record_refs_schema'").fetchone()
    return str(row[0])


def _epoch(store: Path) -> str:
    with sqlite3.connect(store / "canon.db") as connection:
        row = connection.execute("SELECT value FROM meta WHERE key='change_epoch'").fetchone()
    return str(row[0])


def test_open_of_a_current_store_does_not_connect(store: Path, world: FakeWorld) -> None:
    _initialized(store)
    world.connects.clear()
    _opened(store)
    assert world.connects == []


@pytest.mark.parametrize("version", ["4", "999"], ids=["older", "newer"])
@pytest.mark.parametrize("new_replica", [False, True], ids=["replica", "new-replica"])
def test_writable_open_refuses_to_migrate_the_shared_store(
    store: Path, world: FakeWorld, version: str, new_replica: bool
) -> None:
    _initialized(store)
    _set_refs_version(store, version)
    if new_replica:
        (store / PENDING_SYNC_NAME).touch()
    world.statements.clear()

    with pytest.raises(UnmigratedStoreError, match=f"schema {version}, .*canon sync --migrate"):
        _opened(store)

    assert _refs_version(store) == version
    assert not {"SCRIPT", "BEGIN IMMEDIATE"} & set(world.statements)
    assert not (store / PENDING_SYNC_NAME).exists()


@pytest.mark.parametrize("version", ["4", "999"], ids=["older", "newer"])
def test_sync_migrate_changes_the_shared_store_after_a_sync(
    store: Path, world: FakeWorld, cli: Cli, version: str
) -> None:
    current = _initialized(store)
    created = current.create_record(_record("kept"))
    expected = _refs_version(store)
    _set_refs_version(store, version)
    world.statements.clear()

    assert cli("--store", str(store), "sync", "--migrate").json["synced"] is True

    assert world.statements.index("sync") < world.statements.index("SCRIPT")
    assert _refs_version(store) == expected
    assert _matching(_opened(store), "kept") == [created["id"]]


def test_open_of_a_stale_replica_syncs_before_it_checks_the_schema(
    store: Path, world: FakeWorld
) -> None:
    _initialized(store)
    current = _refs_version(store)
    _set_refs_version(store, "999")
    epoch = _epoch(store)
    world.on_sync = lambda: _set_refs_version(store, current)

    _opened(store)

    assert _refs_version(store) == current
    assert _epoch(store) == epoch


@pytest.mark.parametrize("migrate", [False, True], ids=["normal", "migrate"])
def test_only_a_migration_gets_the_long_limit_for_every_call(
    store: Path, monkeypatch: pytest.MonkeyPatch, migrate: bool
) -> None:
    limits: list[object] = []

    def start(path: Path, _url: str, _token: str, **options: object) -> FakeReplica:
        limits.append(options["call_limit"])
        return FakeReplica(str(path), FakeWorld())

    monkeypatch.setattr(turso_backend, "ReplicaProcess", start)
    monkeypatch.setattr(TursoBackend, "_require_libsql", lambda _backend: None)
    monkeypatch.setenv(TOKEN_ENV, "secret-token")
    monkeypatch.delenv("ORCHESTRA_JOB", raising=False)
    with allow_migration() if migrate else nullcontext():
        _initialized(store)

    assert set(limits) == {600.0 if migrate else 60.0}


def test_sync_migrate_covers_a_version_that_arrives_with_the_sync(
    store: Path, world: FakeWorld, cli: Cli
) -> None:
    _initialized(store)
    expected = _refs_version(store)
    world.on_sync = lambda: _set_refs_version(store, "999")
    world.statements.clear()

    cli.ok("--store", str(store), "sync", "--migrate")

    assert "SCRIPT" in world.statements
    assert _refs_version(store) == expected


def test_turso_backend_embedded_replica_contract(
    store: Path, world: FakeWorld, tmp_path: Path
) -> None:
    backend = _opened(store)
    assert world.connects == []

    backend.init(new_config({"contract": "0.1.0"}), {})
    first_sql = world.statements.index("SCRIPT")
    assert world.statements[0] == "sync"
    assert first_sql > 0
    assert world.connects[0]["sync_url"] == "libsql://example.turso.io"
    assert world.connects[0]["auth_token"] == "secret-token"
    assert world.connects[0]["path"] == str(store / "canon.db")

    backend = _opened(store)
    syncs_before = world.syncs
    created = backend.create_record(_record("alpha", depends_on=["beta"], note="x"))
    assert world.syncs == syncs_before + 1
    begin = len(world.statements) - 1 - world.statements[::-1].index("sync")
    assert world.statements[begin + 1] == "BEGIN IMMEDIATE"

    with sqlite3.connect(store / "canon.db") as raw:
        refs = raw.execute("SELECT field, subject FROM record_refs").fetchall()
        assert ("depends_on", "beta") in refs
        with pytest.raises(sqlite3.DatabaseError, match="immutable"):
            raw.execute("UPDATE ops SET seq = seq")
        with pytest.raises(sqlite3.DatabaseError, match="immutable"):
            raw.execute("DELETE FROM ops")

    assert _matching(backend, "alpha") == [created["id"]]
    assert _matching(backend, "other") == []

    token = backend.change_token()
    backend.create_record(_record("gamma"))
    assert backend.change_token() != token

    syncs_before = world.syncs
    with backend.transaction():
        assert world.syncs == syncs_before + 1
        with backend.transaction():
            backend.create_record(_record("delta"))
        assert world.syncs == syncs_before + 1
        assert _matching(backend, "delta") != []
        assert _matching(backend, "alpha") == [created["id"]]
        assert _matching(backend, "missing") == []
        errors: list[str] = []
        chain = backend.read_chain(created["id"])
        backend.check_record_integrity(created["id"], chain, errors)
        backend.check_integrity(errors)
        assert errors == []
        with pytest.raises(StoreError, match="transaction or read snapshot"):
            backend.sync()
    with backend.read_transaction(), pytest.raises(StoreError, match="read snapshot"):
        backend.sync()

    backend.check_integrity(errors)
    assert errors == []

    syncs_before = world.syncs
    assert backend.sync() is True
    assert world.syncs == syncs_before + 1

    backup = Path(backend.backup())
    assert world.syncs == syncs_before + 2
    with sqlite3.connect(backup) as copy:
        assert copy.execute("SELECT COUNT(*) FROM records").fetchone() == (3,)


def test_local_project_sync_does_not_initialize_sqlite(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbid(_backend: SqliteBackend) -> None:
        raise AssertionError("local project sync initializes SQLite")

    monkeypatch.setattr(SqliteBackend, "_initialize_database", forbid)
    assert project.sync() is False


def test_project_sync_delegates_to_backend(project, world: FakeWorld) -> None:
    assert project.sync() is False
    backend = open_backend(project.store_path)
    assert isinstance(backend, SqliteBackend)
    assert backend.sync() is False
    data_root = backend.data_root
    (data_root / "remote.json").write_text(
        json.dumps({"backend": "turso", "sync_url": "libsql://example.turso.io"}),
        encoding="utf-8",
    )
    try:
        assert project.sync() is True
    finally:
        (data_root / "remote.json").unlink()
    assert world.syncs >= 1


def test_turso_backend_wraps_remote_sync_and_write_errors(store: Path, world: FakeWorld) -> None:
    backend = _initialized(store)

    for error in (OSError("net down"), ValueError("bad url"), FakeLibsqlError("remote")):
        world.sync_error = error
        with pytest.raises(StoreError, match="sync failed"):
            backend.sync()
        with pytest.raises(StoreError, match="sync failed"):
            backend.create_record(_record("never"))
    world.sync_error = None
    assert backend.list_records() == []

    world.fail_commit = True
    rollbacks = world.rollbacks
    with pytest.raises(StoreError, match="remote write rejected"):
        backend.create_record(_record("rejected"))
    assert world.rollbacks == rollbacks + 1
    world.fail_commit = False
    assert backend.list_records() == []

    world.connect_error = ValueError("invalid sync url")
    with pytest.raises(StoreError, match=r"cannot open Turso replica"):
        backend.sync()


@pytest.mark.parametrize("token_file", [False, True])
def test_turso_backend_read_only_and_job_read_offline_without_token(
    store: Path, world: FakeWorld, monkeypatch: pytest.MonkeyPatch, token_file: bool
) -> None:
    backend = _initialized(store)
    created = backend.create_record(_record("alpha"))
    connects = len(world.connects)

    monkeypatch.setitem(sys.modules, "libsql", None)
    monkeypatch.delenv(TOKEN_ENV, raising=False)
    if token_file:
        (store / "remote.json").write_text(
            json.dumps(
                {
                    "backend": "turso",
                    "sync_url": "libsql://example.turso.io",
                    "auth_token_file": str(store / "missing-token"),
                }
            ),
            encoding="utf-8",
        )

    reader = _opened(store, read_only=True)
    assert reader.read_record("contract:setting", created["id"]) == created
    assert _matching(reader, "alpha") == [created["id"]]
    assert reader.change_token() == backend.change_token()

    monkeypatch.setenv("ORCHESTRA_JOB", "1")
    job_reader = _opened(store)
    assert job_reader.read_record("contract:setting", created["id"]) == created
    assert _matching(job_reader, "alpha") == [created["id"]]
    assert len(world.connects) == connects


def test_a_copied_context_reads_on_its_own_thread(store: Path, world: FakeWorld) -> None:
    backend = _initialized(store)
    record = backend.create_record(_record("thread-safe read"))
    with backend.read_transaction(), ThreadPoolExecutor() as threads:
        copied = copy_context()
        reader = threads.submit(copied.run, backend.list_records)
        assert reader.result(timeout=2) == [record]


def test_turso_backend_refuses_sync_and_write_when_read_only_or_job(
    store: Path, world: FakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    _initialized(store).create_record(_record("alpha"))
    syncs = world.syncs

    reader = _opened(store, read_only=True)
    with pytest.raises(ReadOnlyStoreError):
        reader.sync()
    with pytest.raises(ReadOnlyStoreError):
        reader.create_record(_record("beta"))
    with pytest.raises(ReadOnlyStoreError):
        reader.backup()

    monkeypatch.setenv("ORCHESTRA_JOB", "1")
    job = _opened(store)
    with pytest.raises(JobWriteError):
        job.sync()
    with pytest.raises(JobWriteError):
        job.create_record(_record("beta"))
    assert world.syncs == syncs


def test_local_store_without_remote_json_keeps_sqlite_backend(tmp_path: Path) -> None:
    assert type(open_backend(tmp_path)) is SqliteBackend


def test_write_retries_only_the_sync_before_begin(store: Path, world: FakeWorld) -> None:
    backend = _initialized(store)
    world.statements.clear()
    world.syncs = 0
    world.sync_error = FakeLibsqlError("net down")
    world.sync_failures = 2

    created = backend.create_record(_record("after-retry"))

    assert world.syncs == 3
    assert len(world.pauses) == 2
    assert max(world.pauses) <= 2
    marks = [line for line in world.statements if line in ("sync", "BEGIN IMMEDIATE")]
    assert marks == ["sync", "sync", "sync", "BEGIN IMMEDIATE"]
    assert _matching(backend, "after-retry") == [created["id"]]


def test_write_gives_up_after_three_failed_syncs(store: Path, world: FakeWorld) -> None:
    backend = _initialized(store)
    world.statements.clear()
    world.syncs = 0
    world.sync_error = FakeLibsqlError("net down")

    with pytest.raises(StoreError, match=r"sync failed.*net down"):
        backend.create_record(_record("never"))

    assert world.syncs == 3
    assert len(world.pauses) == 2
    assert "BEGIN IMMEDIATE" not in world.statements
    assert backend.list_records() == []


def test_sync_that_hits_the_time_limit_is_not_retried(store: Path, world: FakeWorld) -> None:
    backend = _initialized(store)
    world.syncs = 0
    world.sync_error = StoreError("libsql sync ended without an answer (limit 60 seconds)")

    with pytest.raises(StoreError, match="limit 60 seconds"):
        backend.create_record(_record("never"))

    assert world.syncs == 1
    assert world.pauses == []


def test_error_after_begin_is_not_retried(store: Path, world: FakeWorld) -> None:
    backend = _initialized(store)
    world.statements.clear()
    world.syncs = 0
    world.fail_commit = True

    with pytest.raises(StoreError, match="remote write rejected"):
        backend.create_record(_record("rejected"))

    assert world.syncs == 1
    assert world.statements.count("BEGIN IMMEDIATE") == 1
    assert world.pauses == []


def test_explicit_sync_is_not_retried(store: Path, world: FakeWorld) -> None:
    backend = _initialized(store)
    world.syncs = 0
    world.sync_error = FakeLibsqlError("net down")

    with pytest.raises(StoreError, match="sync failed"):
        backend.sync()

    assert world.syncs == 1
    assert world.pauses == []
