from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.types import Message, Receive, Scope, Send

from dashboard.backend.server import app as server_app
from dashboard.backend.server import service
from orchestra.canon.project import Project, open_store
from orchestra.canon.types import Record
from orchestra.tools.github import GitHubPullRequest
from orchestra.views.read.pull_requests import PullRequestListing


def _bounded_events(
    app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
    *,
    after_connect: Callable[[], None],
    refresh_each_read: bool = False,
) -> list[str]:
    pauses = 0

    async def pause(_seconds: float) -> None:
        nonlocal pauses
        pauses += 1
        assert pauses <= 3, "watcher kept running after disconnect"

    def clock() -> float:
        return pauses * (3.0 if refresh_each_read else 0.2)

    monkeypatch.setattr(server_app, "sleep", pause)
    monkeypatch.setattr(server_app, "monotonic", clock)

    async def bounded(scope: Scope, receive: Receive, send: Send) -> None:
        connected = False

        async def read() -> Message:
            if pauses == 3:
                return {"type": "http.disconnect"}
            return await receive()

        async def write(message: Message) -> None:
            nonlocal connected
            await send(message)
            if not connected and message["type"] == "http.response.body" and message["body"]:
                connected = True
                after_connect()

        # TestClient buffers the response. Deliver disconnect to Request so it can finish.
        await app({**scope, "asgi": {"spec_version": "2.4"}}, read, write)

    with TestClient(bounded) as client:
        response = client.get("/api/events")
    assert pauses == 3
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["x-accel-buffering"] == "no"
    return response.text.splitlines()


def test_events_send_one_new_token_after_a_store_write(
    store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = open_store(store)
    before = target.change_token()

    def write_record() -> None:
        _ = target.create(
            record_type="score:effort",
            subject="alpha",
            payload={"goal": "Ship alpha", "kind": "deliver"},
        )

    app = server_app.create_app(target)
    events = _bounded_events(app, monkeypatch, after_connect=write_record)
    after = target.change_token()
    assert before != after
    assert events == [f"data: {before}", "", f"data: {after}", ""]


def test_events_send_a_different_token_after_only_refs_change(
    store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = open_store(store)
    store_token = target.change_token()
    fingerprint = "before"

    def read_refs(_target: Project, _records: Sequence[Record]) -> str:
        return fingerprint

    def change_refs() -> None:
        nonlocal fingerprint
        fingerprint = "after"

    monkeypatch.setattr(service, "refs_fingerprint", read_refs)
    app = server_app.create_app(target)
    with TestClient(app) as client:
        before = client.get("/api/token").json()["token"]
        events = _bounded_events(
            app, monkeypatch, after_connect=change_refs, refresh_each_read=True
        )
        after = client.get("/api/snapshot").json()["token"]
    assert before != after
    assert store_token == target.change_token()
    assert events == [f"data: {before}", "", f"data: {after}", ""]


def test_events_send_a_different_token_after_only_pull_requests_change(
    store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = open_store(store)
    listing: PullRequestListing = ()

    def read_listing() -> PullRequestListing:
        return listing

    def change_listing() -> None:
        nonlocal listing
        listing = (
            GitHubPullRequest(
                1,
                "https://example.com/pull/1",
                "OPEN",
                False,
                None,
                "alpha",
                "abc",
                "feat: add filters",
                120,
                14,
            ),
        )

    app = server_app.create_app(target, read_listing)
    before = target.change_token()
    events = _bounded_events(app, monkeypatch, after_connect=change_listing, refresh_each_read=True)
    with TestClient(app) as client:
        after = client.get("/api/token").json()["token"]
    assert before != after
    assert before == target.change_token()
    assert events == [f"data: {before}", "", f"data: {after}", ""]


def test_snapshot_request_does_not_wait_for_a_slow_pull_request_fetch(store: Path) -> None:
    started = Event()
    release = Event()

    def read_listing() -> PullRequestListing:
        started.set()
        assert release.wait(10)
        return ()

    app = server_app.create_app(open_store(store), read_listing)
    with ThreadPoolExecutor(max_workers=1) as pool, TestClient(app) as client:
        try:
            snapshot = pool.submit(client.get, "/api/snapshot").result(timeout=5)
            assert snapshot.status_code == 200
            assert started.wait(5)
        finally:
            release.set()


def test_slow_event_pull_request_fetch_does_not_block_snapshot(
    store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = Event()
    release = Event()

    def read_listing() -> PullRequestListing:
        started.set()
        assert release.wait(10)
        return ()

    def after_connect() -> None:
        pass

    app = server_app.create_app(open_store(store), read_listing)
    with ThreadPoolExecutor(max_workers=2) as pool, TestClient(app) as client:
        events = pool.submit(_bounded_events, app, monkeypatch, after_connect=after_connect)
        try:
            assert started.wait(5)
            snapshot = pool.submit(client.get, "/api/snapshot").result(timeout=5)
            assert snapshot.status_code == 200
        finally:
            release.set()
        assert events.result(timeout=5) == [f"data: {snapshot.json()['token']}", ""]
