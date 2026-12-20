"""Failure recovery at the Project and backup transaction boundaries."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import pytest

from orchestra.canon.backend import open_backend
from orchestra.canon.errors import StoreError
from orchestra.canon.migrate import apply_steps
from orchestra.canon.project import Project
from orchestra.canon.revision import with_revision
from orchestra.canon.sqlite_backend import SqliteBackend
from orchestra.canon.validation import validate_store


@pytest.fixture
def sqlite_project(project: Project) -> Project:
    metadata = open_backend(project.store_path)
    metadata.write_config({**metadata.load_config(), "backend": "sqlite"})
    return project


def _contents(project: Project) -> str:
    with sqlite3.connect(project.store_path / "canon.db") as connection:
        return "\n".join(connection.iterdump())


def test_failed_event_audit_leaves_no_record_or_op(
    sqlite_project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    sqlite_project.create(record_type="alpha:task", subject="task", payload={"title": "Task"})
    before = _contents(sqlite_project)

    def reject(self: SqliteBackend, record: dict) -> None:
        raise StoreError("injected audit failure")

    monkeypatch.setattr(SqliteBackend, "archive_history", reject)
    with pytest.raises(StoreError, match="injected audit failure"):
        sqlite_project.create(
            record_type="alpha:log",
            subject="task",
            payload={"task": "task", "message": "Event"},
        )
    assert _contents(sqlite_project) == before
    assert sqlite_project.validate() == []


def test_failed_correction_restores_original_event_and_history(
    sqlite_project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    sqlite_project.create(record_type="alpha:task", subject="task", payload={"title": "Task"})
    event = sqlite_project.create(
        record_type="alpha:log",
        subject="task",
        payload={"task": "task", "message": "Event"},
    )
    before = _contents(sqlite_project)

    def reject(self: SqliteBackend, record: dict) -> None:
        raise StoreError("injected audit failure")

    monkeypatch.setattr(SqliteBackend, "archive_history", reject)
    with pytest.raises(StoreError, match="injected audit failure"):
        sqlite_project.correct(event["id"], payload={"message": "Correction"})
    assert _contents(sqlite_project) == before
    assert sqlite_project.get(event["id"]) == event
    assert sqlite_project.validate() == []


def test_nested_write_failure_does_not_poison_outer_transaction(
    sqlite_project: Project,
) -> None:
    backend = open_backend(sqlite_project.store_path)
    record = sqlite_project.create(
        record_type="alpha:task", subject="task", payload={"title": "Task"}
    )
    with backend.transaction():
        with pytest.raises(StoreError, match="already exists"):
            backend.create_record(record)
        changed = backend.write_record(
            {**record, "payload": {"title": "Changed"}},
            expected_revision=record["revision"],
            archive_prior=record,
        )
    assert sqlite_project.get(record["id"]) == changed
    assert sqlite_project.validate() == []


def test_validate_uses_one_snapshot_during_concurrent_write(
    sqlite_project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = sqlite_project.create(
        record_type="alpha:task", subject="task", payload={"title": "Original"}
    )
    writer = open_backend(sqlite_project.store_path)
    original_connect = SqliteBackend._connect
    committed = False

    def write_before_reading_ops(statement: str) -> None:
        nonlocal committed
        if statement == "SELECT DISTINCT record_id FROM ops ORDER BY record_id" and not committed:
            writer.write_record(
                {**record, "payload": {"title": "Updated"}},
                expected_revision=record["revision"],
                archive_prior=record,
            )
            committed = True

    def connect(self: SqliteBackend) -> sqlite3.Connection:
        connection = original_connect(self)
        assert isinstance(connection, sqlite3.Connection)
        if self is not writer:
            connection.set_trace_callback(write_before_reading_ops)
        return connection

    monkeypatch.setattr(SqliteBackend, "_connect", connect)
    errors = sqlite_project.validate()
    assert committed, "the writer must commit before validation reads operation history"
    assert errors == []


def test_validate_uses_matching_event_audit_snapshot_during_concurrent_rewrite(
    sqlite_project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    sqlite_project.create(record_type="alpha:task", subject="task", payload={"title": "Task"})
    event = sqlite_project.create(
        record_type="alpha:log",
        subject="task",
        payload={"task": "task", "message": "Original"},
    )
    writer = open_backend(sqlite_project.store_path)
    original_connect = SqliteBackend._connect
    rewritten = 0

    def rewrite_before_integrity_check(statement: str) -> None:
        nonlocal rewritten
        if statement == "PRAGMA integrity_check" and rewritten == 0:
            with writer.transaction():
                rewritten = apply_steps(
                    writer,
                    [{"map_enum": {"alpha:log.message": {"Original": "Rewritten"}}}],
                    {
                        "namespace": "alpha",
                        "types": {
                            "task": {},
                            "log": {"fields": {"message": {"enum": ["Rewritten"]}}},
                        },
                    },
                )

    def connect(self: SqliteBackend) -> sqlite3.Connection:
        connection = original_connect(self)
        assert isinstance(connection, sqlite3.Connection)
        if self is not writer:
            connection.set_trace_callback(rewrite_before_integrity_check)
        return connection

    monkeypatch.setattr(SqliteBackend, "_connect", connect)
    errors = sqlite_project.validate()
    assert rewritten == 1
    updated = writer.read_record(event["record_type"], event["id"])
    assert not writer.history_exists(event["record_type"], event["id"], event["revision"])
    assert writer.history_exists(updated["record_type"], updated["id"], updated["revision"])
    assert sqlite_project.validate() == []
    assert errors == []


def test_validate_reports_materialized_record_that_disagrees_with_operations(
    sqlite_project: Project,
) -> None:
    record = sqlite_project.create(
        record_type="alpha:task", subject="task", payload={"title": "Original"}
    )
    token = sqlite_project.change_token()
    changed = with_revision({**record, "payload": {"title": "Untracked update"}})
    with closing(sqlite3.connect(sqlite_project.store_path / "canon.db")) as connection, connection:
        connection.execute(
            "UPDATE records SET revision=?, payload_json=?, record_json=? WHERE record_id=?",
            (
                changed["revision"],
                json.dumps(changed["payload"]),
                json.dumps(changed),
                record["id"],
            ),
        )

    assert sqlite_project.validate() == [
        f"{record['id']}: materialized record differs from op fold"
    ]
    delta = sqlite_project.validate_incremental(token)
    assert delta is not None
    assert delta.errors[record["id"]] == sqlite_project.validate()


def test_incremental_validation_checks_revision_and_refs_for_a_changed_row(
    sqlite_project: Project,
) -> None:
    record = sqlite_project.create(
        record_type="alpha:task", subject="task", payload={"title": "Original"}
    )
    token = sqlite_project.change_token()
    changed = {**record, "payload": {"effort": "missing"}}
    with closing(sqlite3.connect(sqlite_project.store_path / "canon.db")) as connection, connection:
        connection.execute(
            "UPDATE records SET record_json=? WHERE record_id=?",
            (json.dumps(changed), record["id"]),
        )

    delta = sqlite_project.validate_incremental(token)
    assert delta is not None
    errors = delta.errors[record["id"]]
    assert any("revision tamper detected" in error for error in errors)
    assert any("record_refs differ from payload" in error for error in errors)
    assert set(errors) == set(sqlite_project.validate())


def test_read_transaction_rejects_writes_on_the_same_backend(sqlite_project: Project) -> None:
    backend = open_backend(sqlite_project.store_path)
    with (
        backend.read_transaction(),
        pytest.raises(StoreError, match="cannot write inside a read snapshot"),
        backend.transaction(),
    ):
        pytest.fail("a write transaction started inside a read snapshot")


def test_validate_rejects_external_records_with_a_live_backend(sqlite_project: Project) -> None:
    store = open_backend(sqlite_project.store_path)
    schemas = sqlite_project.schemas()
    assert validate_store(schemas, []) == []
    with pytest.raises(ValueError, match="records cannot be supplied when validating a live store"):
        validate_store(schemas, [], backend=store)


def test_backup_refuses_invalid_retention_and_active_write(
    sqlite_project: Project,
) -> None:
    backend = open_backend(sqlite_project.store_path)
    with pytest.raises(StoreError, match="at least 1"):
        backend.backup(0)
    with backend.transaction(), pytest.raises(StoreError, match="write transaction"):
        backend.backup()
    assert not (sqlite_project.store_path / "backups").exists()


def test_backup_custom_retention(sqlite_project: Project) -> None:
    backend = open_backend(sqlite_project.store_path)
    for _ in range(4):
        backup = Path(backend.backup(keep=2))
        assert backup.is_file()
    assert len(list((sqlite_project.store_path / "backups").glob("*.db"))) == 2


def test_backup_keeps_later_copies_when_the_clock_does_not_advance(
    sqlite_project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    frozen = datetime(2026, 1, 1, tzinfo=timezone.utc)

    class FrozenClock:
        @staticmethod
        def now(_tz: object = None) -> datetime:
            return frozen

    monkeypatch.setattr("orchestra.canon.sqlite_backend.datetime", FrozenClock)
    backend = open_backend(sqlite_project.store_path)
    for index in range(4):
        sqlite_project.create(
            record_type="alpha:task",
            subject=f"backup-task-{index}",
            payload={"title": f"Task {index}"},
        )
        backend.backup(keep=2)
    backups = list((sqlite_project.store_path / "backups").glob("*.db"))
    assert len(backups) == 2
    counts: list[int] = []
    for path in backups:
        with sqlite3.connect(path) as connection:
            row = connection.execute("SELECT count(*) FROM records").fetchone()
            assert row is not None
            counts.append(int(row[0]))
    assert sorted(counts) == [3, 4]
