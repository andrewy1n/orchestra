from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from contextlib import closing

import pytest
from conftest import make_task

from orchestra.canon.backend import open_backend
from orchestra.canon.errors import StaleWriteError, StoreError
from orchestra.canon.project import NewEvent, Project, open_store
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.canon.validation import ValidationError, _rule_plugins, _RulePlugin


def history_revisions(project: Project, record: dict | Record) -> set[str]:
    return {
        snapshot["revision"]
        for snapshot in open_backend(project.store_path).read_history()
        if snapshot["id"] == record["id"]
    }


def test_open_store_returns_a_project(project, repo):
    assert isinstance(project, Project)
    assert project.store_path == (repo / ".canon").resolve()
    assert project.binding.location == "local"
    assert set(project.schemas().types) >= {"alpha:task", "beta:review"}


def test_get_and_list(project):
    task = make_task(project, "t")
    assert project.get(task["id"]) == task
    assert project.get(task["id"], "task") == task
    assert project.list("alpha:task") == [task]
    assert project.list("log") == []
    with pytest.raises(StoreError, match="is 'alpha:task', not 'alpha:log'"):
        project.get(task["id"], "log")
    with pytest.raises(StoreError, match="unknown record"):
        project.get("rec-00000000-0000-0000-0000-000000000000")


def test_resolve_returns_the_latest_record_of_a_subject(project):
    task = make_task(project, "t")
    successor = project.supersede(task["id"], payload={"owner": "ann"})["record"]
    assert project.resolve("task", "t")["id"] == successor["id"]
    with pytest.raises(StoreError, match="unknown record"):
        project.resolve("task", "ghost")


def test_update_archives_the_prior_revision(project):
    task = make_task(project, "t")
    assert history_revisions(project, task) == set()
    moved = project.update(task["id"], transition="in_progress")
    assert history_revisions(project, task) == {task["revision"]}
    project.update(task["id"], payload={"owner": "ann"})
    assert history_revisions(project, task) == {task["revision"], moved["revision"]}
    assert project.validate() == []


def test_supersede_archives_the_predecessor(project):
    task = make_task(project, "t")
    result = project.supersede(task["id"], payload={"owner": "ann"})
    assert history_revisions(project, task) == {task["revision"]}
    assert result["predecessor"]["revision"] != task["revision"]
    assert project.validate() == []


def test_events_are_archived_when_created(project):
    make_task(project, "t")
    log = project.create(
        record_type="alpha:log", subject="t", payload={"task": "t", "message": "m"}
    )
    assert history_revisions(project, log) == {log["revision"]}


def test_stale_expected_revision_is_refused_and_changes_nothing(project):
    task = make_task(project, "t")
    project.update(task["id"], payload={"owner": "ann"})
    with pytest.raises(StaleWriteError):
        project.update(task["id"], payload={"owner": "bob"}, expected_revision=task["revision"])
    assert project.get(task["id"])["payload"]["owner"] == "ann"


def test_current_revision_is_the_default(project):
    task = make_task(project, "t")
    first = project.update(task["id"], payload={"owner": "ann"})
    second = project.update(task["id"], payload={"owner": "bob"})
    assert second["revision"] != first["revision"]
    assert project.update(
        task["id"], payload={"owner": "ann"}, expected_revision=second["revision"]
    )


def test_update_with_no_revision_check_uses_none(project):
    task = make_task(project, "t")
    with pytest.raises(StoreError, match="expected revision required"):
        project.update(task["id"], payload={"owner": "ann"}, expected_revision=None)


def test_apply_numbers_results_by_operation(project):
    results = project.apply(
        [
            {"op": "create", "type": "alpha:task", "subject": "a", "payload": {"title": "a"}},
            {"op": "create", "type": "alpha:task", "subject": "b", "payload": {}},
            "oops",
            {"op": "update", "id": "rec-00000000-0000-0000-0000-000000000000"},
        ]
    )
    assert [r["line"] for r in results] == [1, 2, 3, 4]
    assert [r["ok"] for r in results] == [True, False, False, False]
    assert [r.get("error") for r in results] == [None, "validation", "store", "not_found"]


def test_snapshot_apply_refuses_concurrent_change(project: Project) -> None:
    token = project.change_token()
    make_task(project, "concurrent")
    with pytest.raises(StaleWriteError):
        project.apply_at_snapshot([], token)


def test_snapshot_apply_rolls_back_partial_writes(project: Project) -> None:
    token = project.change_token()
    operations: list[JsonObject] = [
        {"op": "create", "type": "alpha:task", "subject": "a", "payload": {"title": "a"}},
        {"op": "create", "type": "alpha:task", "subject": "b", "payload": {}},
    ]
    with pytest.raises(ValidationError):
        project.apply_at_snapshot(operations, token)
    assert project.change_token() == token


def test_supersede_failure_leaves_the_original_untouched(project):
    task = make_task(project, "t")
    with pytest.raises(ValidationError):
        project.supersede(task["id"], payload={"depends_on": ["ghost"]})
    assert project.get(task["id"]) == task


def test_chain_state_matches_the_materialized_record(project):
    from orchestra.canon import oplog

    task = make_task(project, "t")
    project.update(task["id"], payload={"owner": "ann"})
    chains = dict(open_backend(project.store_path).iter_chains())
    folded = oplog.fold(chains[task["id"]])
    assert folded == project.get(task["id"])


def test_open_store_after_init_in_a_subdirectory(project, repo):
    nested = repo / "a" / "b"
    nested.mkdir(parents=True)
    assert open_store(nested).store_path == project.store_path


def tamper(project: Project, record_id: str) -> None:
    changed = {**project.get(record_id), "payload": {"title": "tampered"}}
    with closing(sqlite3.connect(project.store_path / "canon.db")) as connection, connection:
        connection.execute(
            "UPDATE records SET record_json=? WHERE record_id=?",
            (json.dumps(changed), record_id),
        )


def test_a_write_does_not_read_unrelated_records(project: Project) -> None:
    unrelated = make_task(project, "unrelated")
    task = make_task(project, "t")
    log = project.create(
        record_type="alpha:log", subject="t", payload={"task": "t", "message": "m"}
    )
    tamper(project, unrelated["id"])

    make_task(project, "new")
    project.update(task["id"], payload={"owner": "ann"})
    successor = project.supersede(task["id"], payload={"owner": "bob"})["record"]
    correction = project.correct(log["id"], payload={"message": "corrected"})["record"]

    assert project.get(successor["id"])["payload"]["owner"] == "bob"
    assert project.get(correction["id"])["payload"]["message"] == "corrected"


def test_a_write_refuses_an_unreadable_referenced_record(project: Project) -> None:
    tamper(project, make_task(project, "t")["id"])
    with pytest.raises(StoreError, match="revision tamper detected"):
        project.create(record_type="alpha:log", subject="t", payload={"task": "t", "message": "m"})


def _log(message: JsonValue, task: str = "t") -> NewEvent:
    return NewEvent(task, {"task": task, "message": message}, f"body of {message}")


def test_appended_events_keep_their_order_and_history(project: Project) -> None:
    make_task(project, "t")

    records = project.append("alpha:log", [_log(f"m{number}") for number in range(250)])

    assert [record["payload"]["message"] for record in records] == [f"m{n}" for n in range(250)]
    assert [project.get(record["id"]) for record in records] == records
    with closing(sqlite3.connect(project.store_path / "canon.db")) as connection:
        written = [
            row[0]
            for row in connection.execute(
                "SELECT ops.record_id FROM ops JOIN records USING (record_id) "
                "WHERE record_type = 'alpha:log' ORDER BY ops.rowid"
            )
        ]
    assert written == [record["id"] for record in records]
    assert history_revisions(project, records[0]) == {records[0]["revision"]}
    assert project.validate() == []


def test_one_invalid_event_leaves_the_store_unchanged(project: Project) -> None:
    make_task(project, "t")
    before = project.records()

    with pytest.raises(ValidationError):
        project.append("alpha:log", [_log("good"), _log("bad", task="absent")])

    assert project.records() == before


def test_append_refuses_a_type_that_is_not_an_event(project: Project) -> None:
    with pytest.raises(StoreError, match="alpha:task records are not events"):
        project.append("alpha:task", [NewEvent("t", {"title": "t"})])


def test_a_correction_applies_once(project: Project) -> None:
    make_task(project, "t")
    log = project.create(
        record_type="alpha:log", subject="t", payload={"task": "t", "message": "m"}
    )
    project.correct(log["id"], payload={"message": "first"})
    with pytest.raises(ValidationError, match="already corrected"):
        project.correct(log["id"], payload={"message": "second"})


def test_a_third_party_rule_finds_referrers_by_any_field(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_task(project, "first", owner="ann")

    def one_task_per_owner(
        record: Record,
        _resolve: Callable[[str, str], Record | None],
        referrers: Callable[[str, str, str], list[Record]],
    ) -> list[str]:
        owner = record["payload"].get("owner")
        taken = isinstance(owner, str) and referrers("alpha:task", "owner", owner)
        return ["owner already has a task"] if taken else []

    rules = (*_rule_plugins(), _RulePlugin("vendor", one_task_per_owner, True, 3, False, None))
    monkeypatch.setattr("orchestra.canon.validation._rule_plugins", lambda: rules)

    with pytest.raises(ValidationError, match="owner already has a task"):
        make_task(project, "second", owner="ann")
    make_task(project, "third", owner="bob")
