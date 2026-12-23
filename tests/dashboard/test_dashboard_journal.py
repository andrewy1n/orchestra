"""Tests for orchestra.views.read.journal model loaders and Agent work."""

from __future__ import annotations

import json
import sys

import helpers as h
import pytest
from conftest import REPO_ROOT, stamped_store

sys.path.insert(0, str(REPO_ROOT))
from orchestra.canon.project import open_store
from orchestra.views.read import (
    journal,
    records,
)
from orchestra.views.read import store as backend_store
from orchestra.views.read import task as task_mod


def _goal(cli, defs, effort: str, kind: str = "deliver") -> None:
    h.create_generic_record(
        cli,
        defs,
        "score:effort",
        subject=effort,
        extra_payload={"goal": f"ship {effort}", "kind": kind},
    )


def _phase(cli, defs, effort: str, subject: str, ordinal: int, *states: str) -> None:
    record = h.create_generic_record(
        cli,
        defs,
        "score:phase",
        subject=subject,
        extra_payload={"title": f"title of {subject}", "ordinal": ordinal, "effort": effort},
    )
    h.transition(cli, "score:phase", record, *states)


def _work_item(cli, defs, effort: str, subject: str, phase: str) -> dict:
    payload = {
        "title": f"title of {subject}",
        "phase": phase,
        "kind": "deliver",
        "assignee": "",
        "effort": effort,
    }
    result = cli(
        "create",
        "--type",
        "score:work-item",
        "--subject",
        subject,
        "--payload",
        json.dumps(payload),
        "--body",
        h.generic_body(defs["score:work-item"]),
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)["record"]


def _record(
    cli, defs, record_type: str, subject: str, payload: dict, body: str | None = None
) -> dict:
    args = ["create", "--type", record_type, "--subject", subject, "--payload", json.dumps(payload)]
    body = body if body is not None else h.generic_body(defs[record_type])
    if body:
        args.extend(["--body", body])
    result = cli(*args)
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)["record"]


def _target(store):
    return open_store(store)


@pytest.fixture()
def defs(resolved_contract):
    return h.record_defs_by_id(resolved_contract)


def _seed_journal(cli, defs, effort: str = "alpha") -> None:
    _goal(cli, defs, effort, kind="repair")
    _phase(cli, defs, effort, "p-one", 1, "in_progress")
    _phase(cli, defs, effort, "p-two", 2)
    _work_item(cli, defs, effort, "j-task-a", "p-one")
    _work_item(cli, defs, effort, "j-task-b", "p-two")
    _work_item(cli, defs, effort, "j-task-c", "p-one")
    _record(
        cli,
        defs,
        "tuner:finding",
        "j-task-b",
        {
            "claim": "root cause",
            "basis": "b",
            "needs": "human",
            "effort": effort,
            "invalidated_when": "w",
        },
    )
    _record(
        cli,
        defs,
        "tuner:finding",
        "j-task-a",
        {
            "claim": "agent claim",
            "basis": "b",
            "needs": "agent",
            "effort": effort,
            "invalidated_when": "w",
        },
    )
    _record(
        cli,
        defs,
        "tuner:finding",
        "effort-note",
        {
            "claim": "effort-wide",
            "basis": "b",
            "needs": "human",
            "effort": effort,
            "invalidated_when": "w",
        },
    )
    answered = _record(
        cli,
        defs,
        "tuner:finding",
        "old-note",
        {
            "claim": "old-scope",
            "basis": "b",
            "needs": "human",
            "effort": effort,
            "invalidated_when": "w",
        },
    )
    h.transition(cli, "tuner:finding", answered, "retracted")


def test_journal_load_returns_types_phase_and_one_line_text(store, cli, defs):
    _seed_journal(cli, defs)
    items = journal.load_journal(_target(store), "alpha")
    by_type = {}
    for item in items:
        by_type.setdefault(item.record_type, []).append(item)

    assert set(by_type) == {"tuner:finding"}
    human = next(i for i in by_type["tuner:finding"] if i.subject == "j-task-b")
    assert human.phase == "p-two"
    assert human.text == "root cause; needs human"
    assert human.open is True
    agent = next(i for i in by_type["tuner:finding"] if i.subject == "j-task-a")
    assert agent.phase == "p-one"
    assert agent.open is False
    effort_note = next(i for i in by_type["tuner:finding"] if i.subject == "effort-note")
    assert effort_note.phase is None
    assert effort_note.open is True
    assert all(item.subject != "old-note" for item in by_type["tuner:finding"])


def test_journal_order_open_first_newest_first(store, cli, defs):
    _goal(cli, defs, "alpha", kind="repair")
    _phase(cli, defs, "alpha", "p-one", 1, "in_progress")
    _work_item(cli, defs, "alpha", "j-task", "p-one")
    older = h.run_cli_48h_ago(
        store,
        "create",
        "--type",
        "tuner:finding",
        "--subject",
        "older-open",
        "--body",
        "## Evidence\n\nb\n\n## Consequence\n\nc\n\n## Follow-up\n\nf",
        "--payload",
        json.dumps(
            {
                "claim": "older-open",
                "basis": "b",
                "needs": "human",
                "effort": "alpha",
                "invalidated_when": "w",
            }
        ),
    )
    newer = _record(
        cli,
        defs,
        "tuner:finding",
        "newer-open",
        {
            "claim": "newer-open",
            "basis": "b",
            "needs": "human",
            "effort": "alpha",
            "invalidated_when": "w",
        },
    )
    _record(
        cli,
        defs,
        "tuner:finding",
        "j-task",
        {
            "claim": "tried",
            "basis": "b",
            "needs": "agent",
            "effort": "alpha",
            "invalidated_when": "w",
        },
    )
    finding = _record(
        cli,
        defs,
        "tuner:finding",
        "j-task",
        {
            "claim": "needs a human",
            "basis": "b",
            "needs": "human",
            "effort": "alpha",
            "invalidated_when": "w",
        },
    )
    items = journal.load_journal(_target(store), "alpha")
    open_items, rest = journal.ordered(items)
    assert [i.open for i in open_items] == [True] * len(open_items)
    assert all(not i.open for i in rest)
    open_ids = [i.id for i in open_items]
    assert open_ids.index(newer["id"]) < open_ids.index(older["id"])
    assert finding["id"] in open_ids
    assert rest
    stamps = [i.recorded_at for i in rest]
    assert stamps == sorted(stamps, reverse=True)


def test_journal_scope_phase_plus_effort_only_open_questions(store, cli, defs):
    _seed_journal(cli, defs)
    items = journal.load_journal(_target(store), "alpha")
    scoped = journal.journal_scope(items, "p-one")
    assert {i.phase for i in scoped} == {"p-one"}
    assert any(i.subject == "j-task-a" for i in scoped)
    assert not any(i.phase == "p-two" or i.phase is None for i in scoped)

    all_items = journal.journal_scope(items, None)
    assert len(all_items) == len(items)


def test_journal_missing_types_do_not_error(store, cli, defs, monkeypatch):
    _goal(cli, defs, "alpha", kind="repair")
    real = backend_store.declared_record_types
    undeclared = set(journal.JOURNAL_TYPES) | {"score:work-item", "score:phase"}

    def declared(target):
        found = real(target)
        return None if found is None else found - undeclared

    monkeypatch.setattr(backend_store, "declared_record_types", declared)
    items = journal.load_journal(_target(store), "alpha")
    assert items == []


def test_journal_failed_read_raises_model_error(store, cli, defs, monkeypatch):
    _goal(cli, defs, "alpha", kind="repair")
    real = records.list_records

    def failing(target, record_type, **kwargs):
        if record_type in journal.JOURNAL_TYPES:
            raise backend_store.ModelError(f"read failed {record_type}")
        return real(target, record_type, **kwargs)

    monkeypatch.setattr(records, "list_records", failing)
    with pytest.raises(backend_store.ModelError):
        journal.load_journal(_target(store), "alpha")


def test_journal_load_drops_orphan_effort_when_several_goals(store, cli, defs):
    _goal(cli, defs, "alpha", kind="repair")
    _goal(cli, defs, "beta", kind="deliver")
    _phase(cli, defs, "alpha", "p-one", 1)
    _work_item(cli, defs, "alpha", "j-task", "p-one")
    _record(
        cli,
        defs,
        "tuner:finding",
        "j-task",
        {
            "claim": "beta try",
            "basis": "b",
            "needs": "human",
            "effort": "beta",
            "invalidated_when": "w",
        },
    )
    _record(
        cli,
        defs,
        "tuner:finding",
        "j-task",
        {
            "claim": "alpha try",
            "basis": "b",
            "needs": "human",
            "effort": "alpha",
            "invalidated_when": "w",
        },
    )
    items = journal.load_journal(_target(store), "alpha")
    findings = [i for i in items if i.record_type == "tuner:finding"]
    assert [i.text for i in findings] == ["alpha try; needs human"]


# --- Agent work on task detail (R8) ---


def _build_agent_task(store, cli, defs):
    del store
    h.create_generic_record(
        cli,
        defs,
        "score:effort",
        subject="alpha",
        extra_payload={"goal": "ship it", "kind": "deliver"},
    )
    _phase(cli, defs, "alpha", "agent-phase", 1, "in_progress")
    task = _work_item(cli, defs, "alpha", "agent-task", "agent-phase")
    h.transition(cli, "score:work-item", task, "in_progress")
    _record(
        cli,
        defs,
        "conductor:execution-report",
        "agent-task",
        {
            "work_item": task["subject"],
            "result": "ok",
            "verdict": "pass",
            "revision": "r2",
            "effort": "alpha",
        },
        "report body line\n" + "\n".join(f"report extra {i}" for i in range(1, 10)),
    )
    return task


@pytest.fixture()
def agent_store(store):
    task = stamped_store(store, "agent-work", _build_agent_task)
    return store, task


def test_agent_work_is_empty_without_assignments(agent_store):
    store, task = agent_store
    detail = task_mod.load_task_detail(_target(store), task["id"])
    assert detail.agent_work == ()
    report = next(event for event in detail.timeline if event.kind == "execution-report")
    assert "report body line" in report.body


def test_journal_retired_types_join_line_parts_with_plain_punctuation(
    store, cli, defs, monkeypatch
):
    _goal(cli, defs, "alpha", kind="repair")
    real = records.list_records
    legacy = {
        "conductor:failed-attempt": {"attempted_action": "tried", "retry_when": "later"},
        "score:continuity-question": {"scope": "goal"},
        "conductor:assignment-amendment": {},
    }

    def with_legacy(target, record_type, **kwargs):
        if record_type not in legacy:
            return real(target, record_type, **kwargs)
        return [
            {
                "id": f"rec-{record_type}",
                "record_type": record_type,
                "subject": "alpha",
                "lifecycle_state": "open",
                "payload": legacy[record_type],
                "body": "## Correction\n\nfixed\n",
            }
        ]

    monkeypatch.setattr(records, "list_records", with_legacy)

    texts = {item.record_type: item.text for item in journal.load_journal(_target(store), "alpha")}

    assert texts["conductor:failed-attempt"] == "tried; don't retry; retry when later"
    assert texts["score:continuity-question"] == "goal, open"
    assert texts["conductor:assignment-amendment"] == "fixed"
