"""Failure recovery at the Project and backup transaction boundaries."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import create_autospec

import pytest

from orchestra.canon.backend import Backend, open_backend
from orchestra.canon.errors import StoreError, UnmigratedStoreError
from orchestra.canon.migrate import apply_steps
from orchestra.canon.project import Project
from orchestra.canon.query import RecordQuery
from orchestra.canon.revision import with_revision
from orchestra.canon.sqlite_backend import SqliteBackend, rotate_store_epoch
from orchestra.canon.validation import validate_store


@pytest.fixture
def sqlite_project(project: Project) -> Project:
    metadata = open_backend(project.store_path)
    metadata.write_config({**metadata.load_config(), "backend": "sqlite"})
    return project


def _contents(project: Project) -> str:
    with sqlite3.connect(project.store_path / "canon.db") as connection:
        return "\n".join(connection.iterdump())


def _reject_history(project: Project) -> None:
    with closing(sqlite3.connect(project.store_path / "canon.db")) as connection:
        connection.execute(
            "CREATE TRIGGER reject_history BEFORE INSERT ON revisions WHEN NEW.archived "
            "BEGIN SELECT RAISE(ABORT, 'injected audit failure'); END"
        )


def test_failed_event_audit_leaves_no_record_or_op(sqlite_project: Project) -> None:
    sqlite_project.create(record_type="alpha:task", subject="task", payload={"title": "Task"})
    _reject_history(sqlite_project)
    before = _contents(sqlite_project)

    with pytest.raises(StoreError, match="injected audit failure"):
        sqlite_project.create(
            record_type="alpha:log",
            subject="task",
            payload={"task": "task", "message": "Event"},
        )
    assert _contents(sqlite_project) == before
    assert sqlite_project.validate() == []


def test_failed_correction_restores_original_event_and_history(sqlite_project: Project) -> None:
    sqlite_project.create(record_type="alpha:task", subject="task", payload={"title": "Task"})
    event = sqlite_project.create(
        record_type="alpha:log",
        subject="task",
        payload={"task": "task", "message": "Event"},
    )
    _reject_history(sqlite_project)
    before = _contents(sqlite_project)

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
    frozen = datetime(2026, 1, 1, tzinfo=UTC)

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


def _sqlite_backend(project: Project, *, read_only: bool = False) -> SqliteBackend:
    backend = open_backend(project.store_path, read_only=read_only)
    assert isinstance(backend, SqliteBackend)
    return backend


def _set_meta(project: Project, key: str, value: str | None) -> None:
    with closing(sqlite3.connect(project.store_path / "canon.db")) as connection:
        if value is None:
            connection.execute("DELETE FROM meta WHERE key=?", (key,))
        else:
            connection.execute("UPDATE meta SET value=? WHERE key=?", (value, key))
        connection.commit()


def _legacy_refs_store(project: Project, version: str, unindexed: tuple[str, ...]) -> str:
    base = project.create(record_type="alpha:task", subject="legacy-base", payload={"title": "T"})
    record = _sqlite_backend(project).create_record(
        {
            **base,
            "id": "rec-00000000-0000-4000-8000-000000000001",
            "subject": "legacy-refs",
            "payload": {"title": "Legacy", "repair": "fix-1", "idea": "idea-1"},
        }
    )
    marks = ", ".join("?" for _ in unindexed)
    with closing(sqlite3.connect(project.store_path / "canon.db")) as connection:
        connection.execute(f"DELETE FROM record_refs WHERE field IN ({marks})", unindexed)
        connection.commit()
    _set_meta(project, "record_refs_schema", version)
    return record["id"]


@pytest.mark.parametrize(
    ("version", "unindexed", "reference"),
    [("6", ("repair",), ("repair", "fix-1")), ("4", ("repair", "idea"), ("idea", "idea-1"))],
)
def test_legacy_refs_version_store_opens_read_only_and_ignores_unindexed_fields(
    sqlite_project: Project,
    version: str,
    unindexed: tuple[str, ...],
    reference: tuple[str, str],
) -> None:
    record_id = _legacy_refs_store(sqlite_project, version, unindexed)

    reader = _sqlite_backend(sqlite_project, read_only=True)
    errors: list[str] = []
    reader.check_integrity(errors)
    record_errors: list[str] = []
    reader.check_record_integrity(record_id, reader.read_chain(record_id), record_errors)
    found = [
        found_id for found_id, _, _ in reader.select_records(RecordQuery(references=(reference,)))
    ]

    assert errors == []
    assert record_errors == []
    assert found == [record_id]


@pytest.mark.parametrize(
    ("unindexed", "reference"),
    [(("repair",), ("repair", "fix-1")), (("repair", "idea"), ("idea", "idea-1"))],
)
def test_current_refs_version_store_reports_the_missing_reference_rows(
    sqlite_project: Project, unindexed: tuple[str, ...], reference: tuple[str, str]
) -> None:
    record_id = _legacy_refs_store(sqlite_project, "7", unindexed)

    reader = _sqlite_backend(sqlite_project, read_only=True)
    errors: list[str] = []
    reader.check_integrity(errors)
    record_errors: list[str] = []
    reader.check_record_integrity(record_id, reader.read_chain(record_id), record_errors)

    assert len(errors) == 1 and f"{record_id}: record_refs differ from payload" in errors[0]
    assert len(record_errors) == 1 and "record_refs differ from payload" in record_errors[0]
    assert list(reader.select_records(RecordQuery(references=(reference,)))) == []


@pytest.mark.parametrize("version", ["5", "8", None])
def test_unsupported_refs_version_refuses_a_read_only_open(
    sqlite_project: Project, version: str | None
) -> None:
    _set_meta(sqlite_project, "record_refs_schema", version)

    with pytest.raises(UnmigratedStoreError, match="canon validate"):
        _sqlite_backend(sqlite_project, read_only=True)


def _token_parts(token: str) -> tuple[str, int]:
    assert len(token) == 64
    return token[:32], int(token[32:], 16)


def test_change_token_keeps_the_epoch_and_counts_writes(sqlite_project: Project) -> None:
    backend = _sqlite_backend(sqlite_project)
    before = backend.change_token()
    assert backend.change_token() == before

    sqlite_project.create(record_type="alpha:task", subject="counted", payload={"title": "T"})
    after = backend.change_token()

    epoch_before, counter_before = _token_parts(before)
    epoch_after, counter_after = _token_parts(after)
    assert epoch_after == epoch_before
    assert counter_after > counter_before


@pytest.mark.parametrize("key", ["change_epoch", "change_counter"])
def test_change_token_refuses_a_store_without_the_change_meta(
    sqlite_project: Project, key: str
) -> None:
    _set_meta(sqlite_project, key, None)

    with pytest.raises(UnmigratedStoreError, match="canon validate"):
        _sqlite_backend(sqlite_project).change_token()


def test_history_mark_and_changes_follow_revision_writes(sqlite_project: Project) -> None:
    backend = _sqlite_backend(sqlite_project)
    first = sqlite_project.create(record_type="alpha:task", subject="first", payload={"title": "T"})
    mark = backend.history_mark()
    assert backend.history_changed_since(mark) == ()

    second = sqlite_project.create(
        record_type="alpha:task", subject="second", payload={"title": "T"}
    )
    backend.archive_history(first)

    assert backend.history_mark() > mark
    assert backend.history_changed_since(mark) == tuple(sorted((first["id"], second["id"])))
    assert backend.history_changed_since(backend.history_mark()) == ()


@pytest.mark.parametrize("mark", [-1, 2**63])
def test_history_changed_since_rejects_a_mark_outside_the_counter_range(
    sqlite_project: Project, mark: int
) -> None:
    with pytest.raises(ValueError, match="SQLite counter"):
        _sqlite_backend(sqlite_project).history_changed_since(mark)


def test_history_mark_refuses_a_store_without_the_history_counter(sqlite_project: Project) -> None:
    _set_meta(sqlite_project, "history_counter", None)

    with pytest.raises(UnmigratedStoreError, match="canon validate"):
        _sqlite_backend(sqlite_project).history_mark()


def test_rotate_change_epoch_replaces_the_epoch_and_keeps_the_counter(
    sqlite_project: Project,
) -> None:
    backend = _sqlite_backend(sqlite_project)
    sqlite_project.create(record_type="alpha:task", subject="rotated", payload={"title": "T"})
    epoch_before, counter_before = _token_parts(backend.change_token())

    backend.rotate_change_epoch()
    epoch_after, counter_after = _token_parts(backend.change_token())

    assert epoch_after != epoch_before
    assert counter_after == counter_before


def test_rotate_store_epoch_rotates_a_sqlite_store_and_rejects_other_backends(
    sqlite_project: Project,
) -> None:
    backend = _sqlite_backend(sqlite_project)
    before = backend.change_token()

    rotate_store_epoch(backend)

    assert backend.change_token() != before
    with pytest.raises(StoreError, match="requires a SQLite store"):
        rotate_store_epoch(create_autospec(Backend, instance=True))


def test_rotate_change_epoch_refuses_a_store_without_an_epoch(sqlite_project: Project) -> None:
    _set_meta(sqlite_project, "change_epoch", None)

    with pytest.raises(UnmigratedStoreError, match="canon validate"):
        _sqlite_backend(sqlite_project).rotate_change_epoch()


def test_backup_due_follows_the_newest_backup_age(sqlite_project: Project) -> None:
    backend = _sqlite_backend(sqlite_project)
    assert backend.backup_due(timedelta(days=1))

    backend.backup()

    assert not backend.backup_due(timedelta(days=1))
    assert backend.backup_due(timedelta(seconds=-1))
