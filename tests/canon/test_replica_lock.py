"""Replica locking across process boundaries and inside read-only jobs."""

from __future__ import annotations

import hashlib
import json
import multiprocessing
import os
import sys
import time
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from multiprocessing.connection import Connection
from pathlib import Path

import pytest

from orchestra.canon.backend import open_backend
from orchestra.canon.config import new_config
from orchestra.canon.errors import StoreLockError
from orchestra.canon.metadata import MetadataFiles
from orchestra.canon.replica_lock import replica_lock
from orchestra.canon.turso_backend import TursoBackend
from orchestra.tools.cli_tool import CliTool
from orchestra.tools.sandbox import SandboxPolicy, attempt_sandboxed, probe_sandbox
from tests.replica_server_support import serve_primary


def _hold(directory: Path, exclusive: bool, ready: Connection) -> None:
    with ready, replica_lock(directory, exclusive=exclusive):
        ready.send(os.getpid())
        ready.poll(20)


@contextmanager
def held_in_process(directory: Path, *, exclusive: bool) -> Generator[int, None, None]:
    context = multiprocessing.get_context("spawn")
    receive, send = context.Pipe()
    process = context.Process(target=_hold, args=(directory, exclusive, send))
    process.start()
    send.close()
    try:
        assert receive.poll(5), "lock holder did not start"
        pid = receive.recv()
        assert isinstance(pid, int)
        yield pid
    finally:
        process.kill()
        process.join(5)
        receive.close()


def test_exclusive_lock_times_out_and_is_released_when_holder_is_killed(tmp_path: Path) -> None:
    directory = tmp_path / "replica"
    directory.mkdir()
    with held_in_process(directory, exclusive=True) as pid:
        started = time.monotonic()
        with (
            pytest.raises(StoreLockError, match=r"after .* seconds") as caught,
            replica_lock(directory, exclusive=False, deadline=started + 0.08),
        ):
            pytest.fail("shared lock overlapped an exclusive lock")
        assert 0.08 <= time.monotonic() - started < 2
        locks = Path("/proc/locks")
        if locks.is_file() and any(f" {pid} " in line for line in locks.read_text().splitlines()):
            assert f"PID {pid}," in str(caught.value)

    with replica_lock(directory, exclusive=True, deadline=time.monotonic()):
        with replica_lock(directory, exclusive=False):
            pass
        with (
            pytest.raises(StoreLockError, match="after 0 seconds"),
            replica_lock(directory, exclusive=True),
        ):
            pytest.fail("exclusive lock was reentered")
    assert list(directory.iterdir()) == []


def test_another_thread_cannot_upgrade_a_shared_lock(tmp_path: Path) -> None:
    def try_write() -> None:
        with replica_lock(tmp_path, exclusive=True, deadline=time.monotonic() + 0.05):
            pytest.fail("exclusive lock overlapped a reader in another thread")

    with replica_lock(tmp_path, exclusive=False), ThreadPoolExecutor() as threads:
        writer = threads.submit(try_write)
        with pytest.raises(StoreLockError, match=r"after .* seconds"):
            writer.result(timeout=2)


def _open_replica(directory: Path, ready: Connection) -> None:
    with ready:
        ready.send("ready")
        ready.recv()
        backend = open_backend(directory)
        assert backend.list_records() == []


def test_concurrent_first_opens_download_only_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = tmp_path / "replica"
    directory.mkdir()
    monkeypatch.setenv("CANON_TURSO_AUTH_TOKEN", "local-test-token")
    monkeypatch.delenv("ORCHESTRA_JOB", raising=False)
    context = multiprocessing.get_context("spawn")
    with serve_primary(tmp_path) as (primary, url):
        (directory / "remote.json").write_text(json.dumps({"backend": "turso", "sync_url": url}))
        MetadataFiles(directory).write_config(new_config({"contract": "0.1.0"}))
        workers = []
        try:
            for _ in range(2):
                parent, child = context.Pipe()
                worker = context.Process(target=_open_replica, args=(directory, child))
                worker.start()
                child.close()
                workers.append((worker, parent))
            for _, parent in workers:
                assert parent.poll(5) and parent.recv() == "ready"
            for _, parent in workers:
                parent.send(None)
            for worker, _ in workers:
                worker.join(10)
                assert worker.exitcode == 0
            assert primary.exports == 1
        finally:
            for worker, parent in workers:
                parent.close()
                if worker.is_alive():
                    worker.kill()
                worker.join()


def test_shared_lock_allows_sandboxed_job_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    probe = probe_sandbox()
    if not probe.available:
        pytest.skip(probe.reason)
    directory = tmp_path / "replica"
    backend = open_backend(directory)
    backend.init(new_config({"contract": "0.1.0"}))
    (directory / "remote.json").write_text('{"backend":"turso","sync_url":"http://127.0.0.1:1"}')
    monkeypatch.delenv("CANON_TURSO_AUTH_TOKEN", raising=False)
    with held_in_process(directory, exclusive=False):
        reader = open_backend(directory, read_only=True)
        with reader.read_transaction():
            result = attempt_sandboxed(
                [
                    sys.executable,
                    "-B",
                    "-c",
                    "import sys; from pathlib import Path; from orchestra.canon.backend import open_backend;"
                    " assert open_backend(Path(sys.argv[1])).list_records() == []",
                    str(directory),
                ],
                SandboxPolicy(writable_paths=(), env={"ORCHESTRA_JOB": "1"}),
                cwd=tmp_path,
                input=None,
                timeout=5,
                env=os.environ,
                backend=probe.backend,
            )
    assert result.returncode == 0, result


def test_plain_store_needs_neither_lock_nor_libsql(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("plain SQLite used replica machinery")

    monkeypatch.setitem(sys.modules, "libsql", None)
    monkeypatch.setattr(TursoBackend, "_access", forbidden)
    monkeypatch.setattr(CliTool, "start_process", forbidden)
    backend = open_backend(tmp_path)
    backend.init(new_config({"contract": "0.1.0"}))
    data = b"plain store content"
    digest = "sha256:" + hashlib.sha256(data).hexdigest()
    with backend.transaction():
        backend.write_content(digest, data)
    assert backend.read_content(digest) == data
