"""canon sync CLI output, refusals, and hook-start upkeep sync."""

from __future__ import annotations

import json
import sqlite3
import sys
import types
from datetime import timedelta
from pathlib import Path
from time import monotonic

import pytest
from conftest import Cli

from orchestra.canon import cli as canon_cli
from orchestra.canon.backend import Backend, open_backend
from orchestra.canon.errors import StoreError, StoreLockError
from orchestra.canon.project import Project
from orchestra.canon.sqlite_backend import SqliteBackend
from orchestra.stage import hooks
from tests.canon.test_replica_lock import held_in_process

TOKEN_ENV = "CANON_TURSO_AUTH_TOKEN"


class FakeLibsqlError(Exception):
    pass


class FakeReplica:
    def __init__(self, path: str, world: FakeWorld) -> None:
        self._inner = sqlite3.connect(path, timeout=10, isolation_level=None)
        self._world = world

    def execute(self, sql: str, parameters: tuple[object, ...] = (), /) -> sqlite3.Cursor:
        return self._inner.execute(sql, parameters)

    def executescript(self, sql: str, /) -> object:
        return self._inner.executescript(sql)

    def commit(self) -> None:
        self._inner.commit()

    def rollback(self) -> None:
        self._inner.rollback()

    def close(self) -> None:
        self._inner.close()

    def sync(self) -> None:
        self._world.syncs += 1
        if self._world.sync_error is not None:
            raise self._world.sync_error


class FakeWorld:
    def __init__(self) -> None:
        self.syncs = 0
        self.sync_error: Exception | None = None

    def module(self) -> types.ModuleType:
        module = types.ModuleType("libsql")

        def connect(path: str, **kwargs: object) -> FakeReplica:
            del kwargs
            return FakeReplica(path, self)

        module.connect = connect  # pyright: ignore[reportAttributeAccessIssue] -- stand-in module
        module.Error = FakeLibsqlError  # pyright: ignore[reportAttributeAccessIssue] -- stand-in module
        return module


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> FakeWorld:
    fake = FakeWorld()
    monkeypatch.setitem(sys.modules, "libsql", fake.module())
    monkeypatch.setenv(TOKEN_ENV, "secret-token")
    monkeypatch.delenv("ORCHESTRA_JOB", raising=False)
    return fake


def _data_root(project: Project) -> Path:
    backend = open_backend(project.store_path)
    assert isinstance(backend, SqliteBackend)
    return backend.data_root


def _enable_turso(project: Project) -> Path:
    data_root = _data_root(project)
    (data_root / "remote.json").write_text(
        json.dumps({"backend": "turso", "sync_url": "libsql://example.turso.io"}),
        encoding="utf-8",
    )
    return data_root


def test_canon_sync_cli_and_hook_start_upkeep(
    cli: Cli, project: Project, world: FakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    local = cli.ok("sync")
    assert local == {"ok": True, "synced": False, "store": str(project.store_path)}

    data_root = _enable_turso(project)
    try:
        remote = cli.ok("sync")
        assert remote == {"ok": True, "synced": True, "store": str(project.store_path)}
        assert world.syncs == 1
    finally:
        (data_root / "remote.json").unlink()

    order: list[str] = []
    opened = hooks.open_backend

    class _Spy:
        def __init__(self, inner: Backend) -> None:
            self._inner = inner

        def sync(self) -> bool:
            order.append("sync")
            return self._inner.sync()

        def backup_due(self, age: timedelta) -> bool:
            order.append("backup_due")
            return self._inner.backup_due(age)

        def backup(self, keep: int = 14) -> str:
            order.append("backup")
            return self._inner.backup(keep)

    def spy_open(path: Path) -> _Spy:
        return _Spy(opened(path))

    def close_sweep(_project: Project, _root: Path) -> list[str]:
        order.append("close_sweep")
        return []

    monkeypatch.setattr(hooks, "open_backend", spy_open)
    monkeypatch.setattr(hooks, "_close_sweep", close_sweep)
    assert hooks._upkeep(project, project.project_root) == []
    assert order[0:2] == ["sync", "backup_due"]
    assert order[-1] == "close_sweep"


def test_canon_sync_refuses_read_only_job_and_store_errors(
    cli: Cli, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    sync_calls = 0

    def fail_sync(_backend: SqliteBackend) -> bool:
        nonlocal sync_calls
        sync_calls += 1
        raise StoreError("sync failed")

    monkeypatch.setattr(SqliteBackend, "sync", fail_sync)

    flagged = cli("--read-only", "sync")
    assert flagged.code == 1
    assert flagged.json["error"] == "read_only"

    monkeypatch.setenv("CANON_READONLY", "1")
    env_readonly = cli("sync")
    assert env_readonly.code == 1
    assert env_readonly.json["error"] == "read_only"
    monkeypatch.delenv("CANON_READONLY", raising=False)

    monkeypatch.setenv("ORCHESTRA_JOB", "1")
    job = cli("sync")
    assert job.code == 1
    assert "error" in job.json
    assert "inside an agent job" in job.json["message"]
    monkeypatch.delenv("ORCHESTRA_JOB", raising=False)

    assert sync_calls == 0
    failed = cli("sync")
    assert sync_calls == 1
    assert failed.code == 1
    assert failed.json["error"] == "store"
    assert failed.json["message"] == "sync failed"


def test_canon_sync_discovers_store_without_replica(
    project: Project,
    world: FakeWorld,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    data_root = _enable_turso(project)
    replica = data_root / "canon.db"
    replica.rename(data_root / "original.db")
    monkeypatch.chdir(project.project_root)

    assert canon_cli.main(["sync"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "ok": True,
        "synced": True,
        "store": str(project.store_path),
    }
    assert world.syncs >= 1
    assert replica.is_file()


def test_canon_sync_recovers_interrupted_first_sync_via_discovery(
    project: Project,
    world: FakeWorld,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    data_root = _enable_turso(project)
    replica = data_root / "canon.db"
    replica.unlink()
    replica.write_bytes(b"")
    pending = data_root / ".turso-sync-pending"
    pending.touch()
    monkeypatch.chdir(project.project_root)

    assert canon_cli.main(["sync"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "ok": True,
        "synced": True,
        "store": str(project.store_path),
    }
    assert world.syncs >= 1
    assert not pending.exists()


def test_hook_start_discovers_and_syncs_missing_replica(
    project: Project,
    world: FakeWorld,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_root = _enable_turso(project)
    replica = data_root / "canon.db"
    replica.unlink()
    monkeypatch.setattr(hooks, "_close_sweep", lambda _project, _root: [])

    result = hooks.cmd_start(hooks.CLAUDE, {"cwd": str(project.project_root)})
    assert result is not None
    assert world.syncs >= 1
    assert replica.is_file()
    assert "session-start failed" not in json.dumps(result)


def test_hook_start_reports_clear_error_when_remote_unreachable(
    project: Project,
    world: FakeWorld,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _enable_turso(project)
    world.sync_error = FakeLibsqlError("remote unreachable")
    sweep_called = False

    def close_sweep(_project: Project, _root: Path) -> list[str]:
        nonlocal sweep_called
        sweep_called = True
        return []

    monkeypatch.setattr(hooks, "_close_sweep", close_sweep)
    result = hooks.cmd_start(hooks.CLAUDE, {"cwd": str(project.project_root)})
    assert result is not None
    rendered = json.dumps(result)
    assert "orchestra session-start failed:" in rendered
    assert "Turso sync failed" in rendered
    assert not sweep_called


def test_project_sync_wait_limit_covers_backend_open(project: Project, world: FakeWorld) -> None:
    data_root = _enable_turso(project)
    try:
        with held_in_process(data_root, exclusive=True):
            started = monotonic()
            with pytest.raises(StoreLockError, match=r"after .* seconds"):
                project.sync(wait_limit=0.05)
            assert 0.05 <= monotonic() - started < 2
        assert world.syncs == 0
        assert project.sync()
        assert world.syncs == 1
    finally:
        (data_root / "remote.json").unlink()
