from collections.abc import Callable
from pathlib import Path

import pytest

from dashboard.backend.server import app as server_app
from dashboard.backend.server import service
from orchestra.canon.errors import StoreError
from orchestra.canon.project import Project, open_store
from tests.dashboard.test_events_endpoint import _bounded_events


def _project_with_sync(store: Path, sync: Callable[[Project], bool]) -> Project:
    class SyncProject(Project):
        def sync(self) -> bool:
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


def test_failed_sync_logs_distinct_errors_and_events_continue(
    store: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    attempts: list[float] = []
    offset = 0.0

    def sync(target: Project) -> bool:
        attempts.append(offset + server_app.monotonic())
        if len(attempts) <= 2:
            raise StoreError("offline")
        if len(attempts) == 3:
            raise StoreError("busy")
        if len(attempts) == 4:
            _create_record(target)
        return True

    monkeypatch.setattr(service, "monotonic", lambda: offset + server_app.monotonic())
    target = _project_with_sync(store, sync)
    before = target.change_token()
    app = server_app.create_app(target)

    for start in (0.0, 9.0):
        offset = start
        assert _bounded_events(
            app, monkeypatch, after_connect=_connected, refresh_each_read=True
        ) == [f"data: {before}", ""]

    offset = 17.0
    events = _bounded_events(app, monkeypatch, after_connect=_connected, refresh_each_read=True)
    after = target.change_token()
    assert after != before
    assert events == [f"data: {after}", ""]
    assert attempts == [0.0, 6.0, 12.0, 17.0, 23.0]
    assert capsys.readouterr().err.splitlines() == [
        "dashboard: store sync failed: offline",
        "dashboard: store sync failed: busy",
    ]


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
