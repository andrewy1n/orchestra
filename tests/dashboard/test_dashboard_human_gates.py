from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from canon_support import make_project

from dashboard.backend.server import service
from orchestra.canon import project as project_mod
from orchestra.canon import record as record_mod
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.phases.progress.attention import GateRow, gate_rows
from orchestra.score.workflow.workflow_blockers import human_gates
from orchestra.views.read import (
    journal,
    store,
)

NOW = datetime(2026, 11, 11, 12, tzinfo=timezone.utc)
EFFORT = "alpha"

At = Callable[[int], None]


@pytest.fixture()
def at(monkeypatch: pytest.MonkeyPatch) -> At:
    stamp = [NOW - timedelta(hours=10)]

    def now() -> str:
        return stamp[0].isoformat()

    def set_minutes(minutes: int) -> None:
        stamp[0] = NOW - timedelta(hours=10) + timedelta(minutes=minutes)

    monkeypatch.setattr(record_mod, "now", now)
    monkeypatch.setattr(project_mod, "now", now)
    return set_minutes


@pytest.fixture()
def project(tmp_path: Path, at: At) -> Project:
    target = make_project(tmp_path)
    _create(target, "score:effort", EFFORT, {"goal": "ship alpha", "kind": "deliver"})
    return target


def _create(
    target: Project, record_type: str, subject: str, payload: JsonObject, body: str | None = None
) -> Record:
    if body is None:
        body = "\n\n".join(
            f"## {section}\n\nText." for section in target.schemas().types[record_type].sections
        )
    return target.create(record_type=record_type, subject=subject, payload=payload, body=body)


def _finding(target: Project, subject: str, needs: str, effort: str = EFFORT) -> Record:
    return _create(
        target,
        "tuner:finding",
        subject,
        {
            "claim": f"claim of {subject}",
            "basis": "observed",
            "needs": needs,
            "effort": effort,
            "invalidated_when": "decision recorded",
        },
    )


def _run(target: Project, subject: str, criterion: str, signed_by: str) -> Record:
    return _create(
        target,
        "tuner:check-run",
        subject,
        {
            "phase": "p",
            "criterion_id": criterion,
            "revision": "abc",
            "result": "pass",
            "effort": EFFORT,
            "method": "manual",
            "signed_by": signed_by,
        },
    )


def _rows(target: Project) -> list[GateRow]:
    return gate_rows(store.catalog_records(target), EFFORT)


def _kinds(target: Project) -> list[tuple[str, str]]:
    return [(row.kind, row.record_id) for row in _rows(target)]


def test_a_human_gate_is_not_a_needs_you_item(project: Project) -> None:
    _finding(project, "decide", "human")
    _run(project, "run-a", "accept-a", "")

    snapshot = service.Reader(project).cache.work_current(NOW)

    assert [item for view in snapshot.efforts for item in view.needs_you] == []
    assert len(_rows(project)) == 2


def test_r13_gate_rows_lists_a_finding_that_needs_a_human(project: Project) -> None:
    finding = _finding(project, "which-backend", "human")
    (item,) = _rows(project)
    assert (item.kind, item.record_id, item.subject, item.text) == (
        "needs-human",
        finding["id"],
        "which-backend",
        "claim of which-backend",
    )


def test_r13_gate_rows_omits_an_agent_finding(project: Project) -> None:
    _finding(project, "which-style", "agent")
    assert _rows(project) == []


def test_r13_gate_rows_omits_retracted_finding(project: Project) -> None:
    finding = _finding(project, "settled", "human")
    project.update(finding["id"], transition="retracted")
    assert _rows(project) == []


@pytest.mark.parametrize("state", ["asserted", "supported", "disputed"])
def test_r13_gate_rows_lists_needs_human_finding_in_open_states(
    project: Project, state: str
) -> None:
    finding = _finding(project, "decide", "human")
    if state != "asserted":
        project.update(finding["id"], transition=state)
    (item,) = _rows(project)
    assert (item.kind, item.record_id, item.subject, item.text) == (
        "needs-human",
        finding["id"],
        "decide",
        "claim of decide",
    )


@pytest.mark.parametrize("state", ["refuted", "retracted"])
def test_r13_gate_rows_omits_closed_needs_human_finding(project: Project, state: str) -> None:
    finding = _finding(project, "decide", "human")
    project.update(finding["id"], transition=state)
    assert _rows(project) == []


def test_r13_gate_rows_omits_finding_that_needs_no_human(project: Project) -> None:
    _finding(project, "agent-only", "agent")
    _finding(project, "done", "none")
    assert _rows(project) == []


def test_r13_gate_rows_lists_unsigned_manual_check(project: Project) -> None:
    run = _run(project, "run-a", "accept-a", "")
    (item,) = _rows(project)
    assert (item.kind, item.record_id) == ("unsigned-check", run["id"])


def test_r13_gate_rows_omits_signed_manual_check(project: Project) -> None:
    _run(project, "run-a", "accept-a", "alice")
    assert _rows(project) == []


def test_r13_gate_rows_lists_unsigned_run_recorded_against_acceptance_id(
    project: Project,
) -> None:
    run = _run(project, "run-a", "accept-a", "")
    (item,) = _rows(project)
    assert (item.kind, item.record_id, item.subject) == ("unsigned-check", run["id"], "run-a")


def test_r13_gate_rows_omits_unsigned_run_after_later_signed_run(project: Project, at: At) -> None:
    at(1)
    _run(project, "run-unsigned", "accept-a", "")
    at(2)
    _run(project, "run-signed", "accept-a", "alice")
    assert _rows(project) == []


def test_r13_gate_rows_lists_unsigned_run_after_earlier_signed_run(
    project: Project, at: At
) -> None:
    at(1)
    _run(project, "run-signed", "accept-a", "alice")
    at(2)
    unsigned = _run(project, "run-unsigned", "accept-a", "")
    assert _kinds(project) == [("unsigned-check", unsigned["id"])]


def test_r13_gate_rows_omits_corrected_unsigned_run(project: Project, at: At) -> None:
    at(1)
    run = _run(project, "run-a", "accept-a", "")
    at(2)
    project.correct(run["id"], payload={"signed_by": "alice"})
    assert _rows(project) == []


@pytest.mark.parametrize(
    ("needs", "state", "expected_open"),
    [
        ("human", "asserted", True),
        ("human", "supported", True),
        ("human", "disputed", True),
        ("human", "refuted", False),
        ("human", "retracted", False),
        ("none", "asserted", False),
        ("none", "supported", False),
        ("none", "disputed", False),
        ("agent", "asserted", False),
    ],
)
def test_r14_journal_marks_finding_open_by_needs_and_state(
    project: Project, needs: str, state: str, expected_open: bool
) -> None:
    finding = _finding(project, "j-finding", needs)
    if state != "asserted":
        project.update(finding["id"], transition=state)
    items = journal.load_journal(project, EFFORT)
    open_ids = {item.id for item in items if item.open}
    assert (finding["id"] in open_ids) is expected_open


KIND_RECORD_TYPE = {
    "needs-human": "tuner:finding",
    "unsigned-check": "tuner:check-run",
}


def _seed_every_kind(target: Project) -> dict[str, Record]:
    finding = _finding(target, "decide", "human")
    run = _run(target, "run-a", "accept-a", "")
    return {
        "needs-human": finding,
        "unsigned-check": run,
    }


@pytest.mark.parametrize("kind", sorted(KIND_RECORD_TYPE))
def test_r15_human_gate_names_the_record_type_it_clears(project: Project, kind: str) -> None:
    _seed_every_kind(project)
    gates = {gate.kind: gate for gate in human_gates(store.catalog_records(project))}
    assert gates[kind].clears == KIND_RECORD_TYPE[kind]


@pytest.mark.parametrize("kind", sorted(KIND_RECORD_TYPE))
def test_r15_session_write_clears_each_kind(project: Project, kind: str) -> None:
    seeded = _seed_every_kind(project)
    if kind == "needs-human":
        project.update(seeded[kind]["id"], payload={"needs": "none"})
    else:
        project.correct(seeded[kind]["id"], payload={"signed_by": "alice"})
    remaining = {gate.record["id"] for gate in human_gates(store.catalog_records(project))}
    assert seeded[kind]["id"] not in remaining
    assert len(remaining) == len(KIND_RECORD_TYPE) - 1
