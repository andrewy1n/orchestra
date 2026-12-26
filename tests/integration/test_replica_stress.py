"""Exercise the embedded replica across independent libsql processes."""

from __future__ import annotations

import json
import multiprocessing
import random
import sqlite3
import time
import uuid
from collections.abc import Generator
from contextlib import closing, contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from statistics import quantiles
from unittest.mock import patch

import pytest

from orchestra.canon.backend import open_backend
from orchestra.canon.config import new_config
from orchestra.canon.errors import StoreError
from orchestra.canon.replica_lock import replica_lock
from orchestra.canon.turso_backend import TursoBackend
from orchestra.canon.types import Record
from tests.replica_server_support import serve_primary


def _record() -> Record:
    record_id = f"rec-{uuid.uuid4()}"
    return {
        "id": record_id,
        "record_type": "contract:setting",
        "subject": record_id,
        "payload": {},
        "lifecycle_state": "active",
        "relationships": {},
        "recorded_at": "2026-01-01T00:00:00+00:00",
        "body": "",
        "revision": "sha256:pending",
    }


@dataclass
class Report:
    writes: list[str]
    reads: list[float]
    write_waits: list[float]
    errors: list[str]


def _load(store: Path, role: str, output: Path, start: Path, stop: Path, locked: bool) -> None:
    report = Report([], [], [], [])
    access = TursoBackend._access

    @contextmanager
    def measured(backend: TursoBackend, *, exclusive: bool) -> Generator[None, None, None]:
        if not locked:
            yield
            return
        before = time.monotonic()
        with access(backend, exclusive=exclusive):
            if not exclusive and role == "read":
                report.reads.append(time.monotonic() - before)
            if exclusive and role == "write":
                report.write_waits.append(time.monotonic() - before)
            yield

    with patch.object(TursoBackend, "_access", measured):
        output.with_suffix(".ready").touch()
        while not start.exists() and not stop.exists():
            time.sleep(0.01)
        while not stop.exists():
            try:
                backend = open_backend(store, read_only=role == "read")
                if role == "write":
                    report.writes.append(backend.create_record(_record())["id"])
                elif role == "read":
                    backend.list_records()
                else:
                    backend.sync()
            except StoreError as error:
                report.errors.append(str(error))
                stop.touch()
                break
            if role == "write" and locked:
                time.sleep(random.uniform(1, 5))
            elif role != "write":
                time.sleep(0.05)
    output.write_text(json.dumps(vars(report)))


def _hold_write_lock(store: Path, holder: Path, start: Path, stop: Path, locked: bool) -> None:
    access = replica_lock(store, exclusive=True) if locked else nullcontext()
    with access, closing(sqlite3.connect(store / "canon.db", isolation_level=None)) as connection:
        connection.execute("BEGIN IMMEDIATE")
        holder.with_suffix(".ready").touch()
        while not start.exists() and not stop.exists():
            time.sleep(0.01)
        release = time.monotonic() + 1
        while not stop.exists() and (not locked or time.monotonic() < release):
            time.sleep(0.01)
        connection.execute("ROLLBACK")


def _run_load(store: Path, directory: Path, locked: bool) -> list[Report]:
    context = multiprocessing.get_context("spawn")
    start, stop = directory / "start", directory / "stop"
    roles = ["write"] * 4 + ["read"] * 4 + ["sync"]
    outputs = [directory / f"worker-{index}.json" for index in range(len(roles))]
    holder = directory / "holder"
    processes = [
        context.Process(target=_load, args=(store, role, output, start, stop, locked))
        for role, output in zip(roles, outputs, strict=True)
    ]
    processes.append(
        context.Process(target=_hold_write_lock, args=(store, holder, start, stop, locked))
    )
    try:
        for process in processes:
            process.start()
        pending = {output.with_suffix(".ready") for output in (*outputs, holder)}
        deadline = time.monotonic() + 10
        while pending and time.monotonic() < deadline:
            pending = {path for path in pending if not path.exists()}
            if pending:
                time.sleep(0.05)
        assert not pending, f"workers did not start: {pending}"
        start.touch()
        deadline = time.monotonic() + (15 if locked else 60)
        while not stop.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        stop.touch()
        deadline = time.monotonic() + 15
        for process in processes:
            process.join(max(0, deadline - time.monotonic()))
        reports = [
            Report(**json.loads(output.read_text())) for output in outputs if output.is_file()
        ]
        if locked or not any(report.errors for report in reports):
            assert [process.exitcode for process in processes] == [0] * len(processes)
        return reports
    finally:
        for process in processes:
            if process.is_alive():
                process.kill()
            if process.pid is not None:
                process.join()


@pytest.mark.parametrize("locked", [False, True], ids=["without-lock", "with-lock"])
def test_real_replica_under_concurrent_load(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, locked: bool
) -> None:
    store = tmp_path / "replica"
    store.mkdir()
    monkeypatch.setenv("CANON_TURSO_AUTH_TOKEN", "local-test-token")
    monkeypatch.delenv("ORCHESTRA_JOB", raising=False)
    with serve_primary(tmp_path) as (primary, url):
        (store / "remote.json").write_text(json.dumps({"backend": "turso", "sync_url": url}))
        backend = open_backend(store)
        backend.init(new_config({"contract": "0.1.0"}))
        reports = _run_load(store, tmp_path, locked)
        errors = [error for report in reports for error in report.errors]
        if not locked:
            assert errors, "concurrent use without the lock reported no replica errors"
            print(f"Without the lock: {errors}")
            return

        assert errors == []
        expected = sorted(record_id for report in reports for record_id in report.writes)
        assert expected
        assert len(set(expected)) == len(expected)
        backend.sync()
        assert sorted(record["id"] for record in backend.list_records()) == expected
        with closing(sqlite3.connect(primary.path)) as connection:
            assert [
                row[0]
                for row in connection.execute("SELECT record_id FROM records ORDER BY record_id")
            ] == expected
        errors = []
        backend.check_integrity(errors)
        assert errors == []
        with closing(sqlite3.connect(store / "canon.db")) as connection:
            assert connection.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        for name, waits in (
            ("read", [wait for report in reports for wait in report.reads]),
            ("write", [wait for report in reports for wait in report.write_waits]),
        ):
            p95 = quantiles(waits, n=20, method="inclusive")[18]
            print(f"{name} lock waits: p95={p95:.3f}s max={max(waits):.3f}s")
