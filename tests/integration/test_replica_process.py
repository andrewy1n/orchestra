"""Run the real libsql client in a child process that ends itself after a time limit."""

from __future__ import annotations

import multiprocessing
import os
import signal
import socket
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from multiprocessing.connection import Connection
from pathlib import Path

import pytest

from orchestra.canon.errors import StoreError, StoreLockError
from orchestra.canon.replica_lock import held_descriptor, replica_lock
from orchestra.canon.replica_process import ReplicaProcess
from tests.replica_server_support import serve_primary

LIMIT = 3.0


@contextmanager
def silent_server() -> Generator[tuple[str, threading.Event], None, None]:
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(8)
    accepted = threading.Event()
    connections: list[socket.socket] = []

    def accept() -> None:
        while True:
            try:
                connection, _ = listener.accept()
            except OSError:
                return
            connections.append(connection)
            accepted.set()

    thread = threading.Thread(target=accept, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{listener.getsockname()[1]}", accepted
    finally:
        listener.close()
        thread.join(2)
        for connection in connections:
            connection.close()


def _call_during_hold(directory: Path, url: str, ready: Connection) -> None:
    with ready, replica_lock(directory, exclusive=True):
        ready.send("locked")
        ReplicaProcess(
            directory / "canon.db",
            url,
            "token",
            lock_descriptor=held_descriptor(directory),
            first_download=True,
            download_limit=LIMIT * 2,
        )


def test_call_that_never_returns_ends_at_its_limit_and_other_threads_run(tmp_path: Path) -> None:
    ticks = 0
    stop = threading.Event()

    def count() -> None:
        nonlocal ticks
        while not stop.is_set():
            ticks += 1
            time.sleep(0.01)

    counter = threading.Thread(target=count)
    with silent_server() as (url, accepted):
        counter.start()
        started = time.monotonic()
        try:
            with pytest.raises(StoreError, match=r"libsql connect .*limit 2 seconds"):
                ReplicaProcess(
                    tmp_path / "canon.db", url, "token", first_download=True, download_limit=2.0
                )
        finally:
            stop.set()
            counter.join()
        elapsed = time.monotonic() - started
        assert accepted.is_set()
    assert 1.5 <= elapsed < 10
    assert ticks > 100


def test_lock_stays_held_until_the_child_ends_after_the_parent_dies(tmp_path: Path) -> None:
    directory = tmp_path / "replica"
    directory.mkdir()
    context = multiprocessing.get_context("spawn")
    receive, send = context.Pipe()
    with silent_server() as (url, accepted):
        parent = context.Process(target=_call_during_hold, args=(directory, url, send))
        parent.start()
        send.close()
        try:
            assert receive.poll(10)
            assert receive.recv() == "locked"
            assert accepted.wait(20), "the child did not call the server"
        finally:
            parent.kill()
            parent.join(5)
            receive.close()

        with (
            pytest.raises(StoreLockError, match=r"after .* seconds"),
            replica_lock(directory, exclusive=True, deadline=time.monotonic() + 0.2),
        ):
            pytest.fail("the lock was free while the child was running")

        started = time.monotonic()
        with replica_lock(directory, exclusive=True, deadline=started + LIMIT * 6):
            assert time.monotonic() - started < LIMIT * 6


def test_results_hold_all_rows_and_a_dead_child_reports_the_call(tmp_path: Path) -> None:
    store = tmp_path / "replica"
    store.mkdir()
    with serve_primary(tmp_path) as (_, url):
        connection = ReplicaProcess(store / "canon.db", url, "token", first_download=True)
        try:
            connection.executescript("CREATE TABLE items (name TEXT, size INTEGER)")
            connection.execute("BEGIN IMMEDIATE")
            inserted = connection.execute(
                "INSERT INTO items VALUES (?, ?), (?, ?)", ("a", 1, "b", 2)
            )
            assert inserted.rowcount == 2
            result = connection.execute("SELECT name, size FROM items ORDER BY name")
            assert result.fetchone() == ("a", 1)
            assert list(result) == [("b", 2)]
            assert result.fetchone() is None
            assert connection.execute("SELECT name FROM items").fetchall() == [("a",), ("b",)]
            connection.rollback()
            os.kill(connection.pid, signal.SIGKILL)
            with pytest.raises(StoreError, match=r"libsql execute .*limit 60 seconds") as caught:
                connection.execute("SELECT 1")
            assert "unknown" not in str(caught.value)
            with pytest.raises(StoreError, match="refused"):
                connection.sync()
        finally:
            connection.close()
        connection.close()

        committing = ReplicaProcess(store / "canon.db", url, "token")
        try:
            os.kill(committing.pid, signal.SIGKILL)
            with pytest.raises(StoreError, match=r"commit result is unknown.*Read the record"):
                committing.commit()
        finally:
            committing.close()
