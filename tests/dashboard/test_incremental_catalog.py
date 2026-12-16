from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Literal

import pytest
from dashboard_seed_support import seed_project

from dashboard.backend.server import service
from orchestra.canon.project import Project, RecordChanges
from orchestra.canon.types import Record
from orchestra.views.read import store


class Reads:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.record_selects = 0
        self.full_reads = 0
        self.selected_rows = 0
        connect = sqlite3.connect

        def traced_connect(
            database: str | Path,
            *,
            uri: bool = False,
            timeout: float = 5,
            isolation_level: Literal["DEFERRED", "IMMEDIATE", "EXCLUSIVE"] | None = "DEFERRED",
        ) -> sqlite3.Connection:
            connection = connect(
                database, uri=uri, timeout=timeout, isolation_level=isolation_level
            )
            connection.set_trace_callback(self.trace)
            return connection

        records = Project.records
        changed_since = Project.records_changed_since

        def counted_records(target: Project) -> list[Record]:
            self.full_reads += 1
            return records(target)

        def counted_changes(target: Project, token: str) -> RecordChanges | None:
            changes = changed_since(target, token)
            self.selected_rows += len(changes.records) if changes else 0
            return changes

        monkeypatch.setattr(sqlite3, "connect", traced_connect)
        monkeypatch.setattr(Project, "records", counted_records)
        monkeypatch.setattr(Project, "records_changed_since", counted_changes)

    def trace(self, statement: str) -> None:
        if statement.startswith("SELECT records.record_json"):
            self.record_selects += 1

    def reset(self) -> None:
        self.record_selects = 0
        self.full_reads = 0
        self.selected_rows = 0


@pytest.fixture()
def project(tmp_path: Path) -> Project:
    return seed_project(tmp_path)


@pytest.fixture()
def reads(monkeypatch: pytest.MonkeyPatch) -> Reads:
    monkeypatch.setattr(store, "_catalog_cache", {})
    return Reads(monkeypatch)


def _snapshot(project: Project) -> dict[str, object]:
    payload = service.Reader(project).snapshot().model_dump()
    del payload["generated_at"]
    return payload


def _cold_snapshot(project: Project) -> dict[str, object]:
    store._catalog_cache.clear()
    return _snapshot(project)


def _token_counter(project: Project) -> int:
    return int(project.change_token()[32:], 16)


def _first_task(project: Project) -> Record:
    return project.list("score:work-item")[0]


def test_refresh_after_one_write_reads_only_the_changed_row(project: Project, reads: Reads) -> None:
    reader = service.Reader(project)
    reader.snapshot()
    assert reads.full_reads == 1
    reads.reset()

    project.update(_first_task(project)["id"], transition="done")
    reads.reset()
    refreshed = reader.snapshot().model_dump()
    del refreshed["generated_at"]

    assert reads.full_reads == 0
    assert reads.record_selects == 1
    assert reads.selected_rows == 1
    assert refreshed == _cold_snapshot(project)


def test_refresh_after_a_write_to_another_record_type_matches_a_cold_catalog(
    project: Project, reads: Reads
) -> None:
    reader = service.Reader(project)
    reader.snapshot()
    reads.reset()

    project.create(
        record_type="composer:idea",
        subject="second-idea",
        payload={"effort": "e", "status": "open", "kind": "deliver"},
        body="## Problem\n\nP",
    )
    refreshed = reader.snapshot().model_dump()
    del refreshed["generated_at"]
    incremental = store.load_catalog(project, project.change_token())

    assert reads.full_reads == 0
    assert reads.selected_rows == 1
    cold = _cold_snapshot(project)
    assert refreshed == cold
    assert incremental.records == store.load_catalog(project, project.change_token()).records


def test_refresh_without_a_write_reads_no_records(project: Project, reads: Reads) -> None:
    reader = service.Reader(project)
    reader.snapshot()
    reads.reset()
    reader.snapshot()
    assert reads.record_selects == 0
    assert reads.full_reads == 0


def test_a_new_epoch_reloads_the_full_catalog(project: Project, reads: Reads) -> None:
    reader = service.Reader(project)
    reader.snapshot()
    reads.reset()

    with sqlite3.connect(project.store_path / "canon.db") as connection:
        connection.execute("UPDATE meta SET value=? WHERE key='change_epoch'", ("f" * 32,))
    refreshed = reader.snapshot().model_dump()
    del refreshed["generated_at"]

    assert reads.full_reads == 1
    assert reads.selected_rows == 0
    assert refreshed["token"].partition(".")[0] == project.change_token()
    assert refreshed == _cold_snapshot(project)


def test_a_counter_behind_the_cache_reloads_the_full_catalog(
    project: Project, reads: Reads
) -> None:
    project.update(_first_task(project)["id"], transition="done")
    reads.reset()
    reader = service.Reader(project)
    reader.snapshot()
    reads.reset()

    with sqlite3.connect(project.store_path / "canon.db") as connection:
        connection.execute(
            "UPDATE meta SET value=CAST(value AS INTEGER) - 2 WHERE key='change_counter'"
        )
    refreshed = reader.snapshot().model_dump()
    del refreshed["generated_at"]

    assert reads.full_reads == 1
    assert refreshed == _cold_snapshot(project)


def test_a_deleted_record_refreshes_without_a_full_catalog_read(
    project: Project, reads: Reads
) -> None:
    reader = service.Reader(project)
    reader.snapshot()
    idea = project.list("composer:idea")[0]
    with sqlite3.connect(project.store_path / "canon.db") as connection:
        connection.execute("DELETE FROM records WHERE record_id=?", (idea["id"],))
    reads.reset()

    refreshed = reader.snapshot().model_dump()
    del refreshed["generated_at"]

    assert reads.full_reads == 0
    assert reads.record_selects == 1
    assert reads.selected_rows == 0
    assert refreshed == _cold_snapshot(project)


def test_each_write_in_a_series_refreshes_from_the_previous_counter(
    project: Project, reads: Reads
) -> None:
    reader = service.Reader(project)
    reader.snapshot()
    for index in range(3):
        reads.reset()
        project.create(
            record_type="composer:idea",
            subject=f"idea-{index}",
            payload={"effort": "e", "status": "open", "kind": "deliver"},
            body="## Problem\n\nP",
        )
        reader.snapshot()
        assert reads.full_reads == 0
        assert reads.selected_rows == 1
    incremental = reader.snapshot().model_dump()
    del incremental["generated_at"]
    assert incremental == _cold_snapshot(project)
