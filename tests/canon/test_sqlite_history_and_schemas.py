"""Stored history, byte-valued rows, and schema syncs under full and incremental validation."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing

import pytest

from orchestra.canon.backend import open_backend
from orchestra.canon.project import Project


@pytest.fixture
def sqlite_project(project: Project) -> Project:
    metadata = open_backend(project.store_path)
    metadata.write_config({**metadata.load_config(), "backend": "sqlite"})
    return project


def test_validate_decodes_a_record_stored_as_a_blob(sqlite_project: Project) -> None:
    record = sqlite_project.create(
        record_type="alpha:task", subject="task", payload={"title": "Task"}
    )
    with closing(sqlite3.connect(sqlite_project.store_path / "canon.db")) as connection, connection:
        connection.execute(
            "UPDATE records SET record_json=CAST(record_json AS BLOB) WHERE record_id=?",
            (record["id"],),
        )

    assert sqlite_project.validate() == []


def test_history_only_changes_leave_the_change_token_alone(sqlite_project: Project) -> None:
    record = sqlite_project.create(
        record_type="alpha:task", subject="task", payload={"title": "Task"}
    )
    backend = open_backend(sqlite_project.store_path)
    token = sqlite_project.change_token()

    backend.archive_history(record)
    assert sqlite_project.change_token() == token
    backend.delete_history_snapshot(record["record_type"], record["id"], record["revision"])
    assert sqlite_project.change_token() == token


def test_incremental_validation_checks_history_rows_of_a_changed_record(
    sqlite_project: Project,
) -> None:
    record = sqlite_project.create(
        record_type="alpha:task", subject="task", payload={"title": "Task"}
    )
    token = sqlite_project.change_token()
    with closing(sqlite3.connect(sqlite_project.store_path / "canon.db")) as connection, connection:
        connection.execute(
            "INSERT INTO revisions VALUES (?, ?, ?, 1)",
            (record["id"], "forged", json.dumps(record)),
        )
    sqlite_project.update(record["id"], payload={"title": "Changed"})

    delta = sqlite_project.validate_incremental(token)

    assert delta is not None
    errors = delta.errors[record["id"]]
    assert any("history tamper detected" in error for error in errors)
    assert set(errors) <= set(sqlite_project.validate())


def test_a_schema_change_makes_the_saved_validation_unusable(sqlite_project: Project) -> None:
    saved = sqlite_project.validation_snapshot()
    assert sqlite_project.validate_incremental(saved.token, saved.schemas) is not None

    backend = open_backend(sqlite_project.store_path)
    text = backend.read_snapshot("alpha")
    assert text is not None
    backend.write_snapshot("alpha", text + "\n")

    assert sqlite_project.validate_incremental(saved.token, saved.schemas) is None
