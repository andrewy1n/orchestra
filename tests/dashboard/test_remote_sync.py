import threading
from collections.abc import Callable
from pathlib import Path
from time import monotonic

import pytest
from fastapi.testclient import TestClient

from dashboard.backend.server import app as server_app
from dashboard.backend.server import service
from orchestra.canon.backend import open_backend
from orchestra.canon.errors import StoreError
from orchestra.canon.project import Project, open_store
from orchestra.canon.sqlite_backend import SqliteBackend
from tests.canon.test_replica_lock import held_in_process
from tests.dashboard.test_events_endpoint import _bounded_events


def _project_with_sync(store: Path, sync: Callable[[Project], bool]) -> Project:
    class SyncProject(Project):
        def sync(self, *, wait_limit: float | None = None) -> bool:
            assert wait_limit == 1.5
            assert not self.read_only
            return sync(self)

    target = open_store(store)
    return SyncProject(target.project_root, target.store_path, target.binding)


def _create_record(target: Project) -> None:
    _ = target.create(
        record_type="score:effort",
        subject="synced",
        payload={"goal": "Reach the dashboard", "kind": "deliver"},
    )


def _connected() -> None:
    pass


def test_remote_sync_changes_the_events_token(store: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    attempts: list[float] = []

    def sync(target: Project) -> bool:
        attempts.append(server_app.monotonic())
        if len(attempts) == 2:
            _create_record(target)
        return True

    monkeypatch.setattr(service, "monotonic", lambda: server_app.monotonic())
    target = _project_with_sync(store, sync)
    before = target.change_token()
    events = _bounded_events(
        server_app.create_app(target), monkeypatch, after_connect=_connected, refresh_each_read=True
    )
    assert attempts == [0.0, 6.0]
    after = target.change_token()
    assert after != before
    assert events == [f"data: {before}", "", f"data: {after}", ""]


def test_failed_sync_logs_each_failure_and_marks_the_token(
    store: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    attempts: list[float] = []
    offset = 0.0

    def sync(target: Project) -> bool:
        attempts.append(offset + server_app.monotonic())
        if len(attempts) <= 2:
            raise StoreError("offline")
        if len(attempts) == 3:
            _create_record(target)
        return True

    monkeypatch.setattr(service, "monotonic", lambda: offset + server_app.monotonic())
    target = _project_with_sync(store, sync)
    before = target.change_token()
    marked = service.api_token(before, "", "", "", "offline")
    app = server_app.create_app(target)

    assert _bounded_events(app, monkeypatch, after_connect=_connected, refresh_each_read=True) == [
        f"data: {marked}",
        "",
    ]

    offset = 9.0
    events = _bounded_events(app, monkeypatch, after_connect=_connected, refresh_each_read=True)
    after = target.change_token()
    assert after != before
    assert events == [f"data: {marked}", "", f"data: {after}", ""]
    assert attempts == [0.0, 6.0, 12.0]
    assert capsys.readouterr().err.splitlines() == [
        "dashboard: store sync failed: offline",
        "dashboard: store sync failed: offline",
    ]


def test_sync_failure_is_reported_in_snapshot_and_hub(
    store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def sync(_target: Project) -> bool:
        raise StoreError("Turso sync failed: offline")

    target = _project_with_sync(store, sync)
    with TestClient(server_app.create_app(target)) as client:
        token = client.get("/api/token").json()["token"]
        snapshot = client.get("/api/snapshot").json()
        hub = client.get("/api/hub").json()
    assert snapshot["sync_error"] == "Turso sync failed: offline"
    assert snapshot["token"] == token
    assert hub["sync_error"] == "Turso sync failed: offline"


def test_local_sync_is_probed_once_across_streams(
    store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempts: list[float] = []
    offset = 0.0

    def sync(target: Project) -> bool:
        attempts.append(offset + server_app.monotonic())
        return Project.sync(target)

    monkeypatch.setattr(service, "monotonic", lambda: offset + server_app.monotonic())
    target = _project_with_sync(store, sync)
    before = target.change_token()
    app = server_app.create_app(target)
    for start in (0.0, 9.0):
        offset = start
        assert _bounded_events(
            app, monkeypatch, after_connect=_connected, refresh_each_read=True
        ) == [f"data: {before}", ""]
    assert attempts == [0.0]


def test_busy_replica_preserves_the_sync_error_without_logging(
    store: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    target = open_store(store)
    backend = open_backend(target.store_path)
    assert isinstance(backend, SqliteBackend)
    remote = backend.data_root / "remote.json"
    monkeypatch.setenv("CANON_TURSO_AUTH_TOKEN", "local-test-token")
    remote.write_text('{"backend":"turso","sync_url":"http://127.0.0.1:1"}')
    try:
        sync = service.StoreSync(target)
        sync.error = "previous sync error"
        with held_in_process(backend.data_root, exclusive=True):
            started = monotonic()
            worker = threading.Thread(target=sync.refresh)
            worker.start()
            worker.join(2)
            assert not worker.is_alive()
        assert sync.error == "previous sync error"
        assert capsys.readouterr().err == ""
        assert sync.next_attempt > started
    finally:
        remote.unlink()
