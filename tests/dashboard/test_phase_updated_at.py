from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone

from conftest import REPO_ROOT

sys.path.insert(0, str(REPO_ROOT))
from orchestra.canon.types import JsonObject, Record
from orchestra.views.read.phase import PhaseRow
from orchestra.views.read.snapshot import _max_check_stamp_by_phase, _phase_updated_at

PHASE = "build"


def _at(minute: int) -> str:
    return (datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(minutes=minute)).isoformat()


def _record(
    record_id: str,
    record_type: str,
    subject: str,
    minute: int,
    payload: JsonObject,
    *,
    state: str,
) -> Record:
    return {
        "id": record_id,
        "record_type": record_type,
        "subject": subject,
        "lifecycle_state": state,
        "relationships": {},
        "revision": record_id,
        "recorded_at": _at(minute),
        "payload": payload,
    }


def _task(
    task_id: str,
    subject: str,
    state: str,
    minute: int,
    *,
    phase: str = PHASE,
    effort: str = "alpha",
) -> Record:
    return _record(
        task_id,
        "score:work-item",
        subject,
        minute,
        {"title": subject, "assignee": "", "phase": phase, "effort": effort},
        state=state,
    )


def _check(check_id: str, subject: str, minute: int, *, effort: str = "alpha") -> Record:
    payload: JsonObject = {
        "phase": "p",
        "criterion_id": "<acc>",
        "revision": "abc",
        "result": "pass",
        "method": "check",
        "signed_by": "",
        "effort": effort,
    }
    return _record(check_id, "tuner:check-run", subject, minute, payload, state="recorded")


def _row() -> PhaseRow:
    return PhaseRow("build", "Build", 1, "done", 1, 1, id="phase-1")


def _updated(
    tasks: list[Record],
    checks: list[Record],
    assignments: list[Record] | None = None,
    reports: list[Record] | None = None,
) -> datetime | None:
    phase_records = [_record("phase-1", "score:phase", PHASE, 1, {}, state="done")]
    return _phase_updated_at(
        _row(),
        phase_records,
        tasks,
        assignments or [],
        reports or [],
        _max_check_stamp_by_phase(tasks, checks),
    )


def test_phase_updated_at_matches_check_ownership() -> None:
    tasks = [
        _task("t-short", "ship", "done", 2),
        _task("t-long", "ship-ui", "done", 3),
        _task("t-same-late", "ship", "done", 4),
        _task("t-old", "ship-ui-copy", "superseded", 5),
        _task("t-other", "other", "done", 6, phase="other"),
        _task("t-withdrawn", "ship-ui-theme", "withdrawn", 7),
        _task("t-effort", "notes", "done", 8, effort="beta"),
    ]
    checks = [
        _check("c-short", "ship", 10),
        _check("c-long", "ship-ui-panel", 20),
        _check("c-copy", "ship-ui-copy-check", 30),
        _check("c-theme", "ship-ui-theme-check", 40),
        _check("c-effort", "notes-body", 50, effort="beta"),
        _check("c-wrong-effort", "notes-body", 60, effort="alpha"),
        _check("c-extra", "ship-extra", 70),
        _check("c-foreign", "foreign", 80),
    ]
    reports = [
        _record(
            "r1",
            "conductor:execution-report",
            "r1",
            90,
            {"work_item": "ship"},
            state="recorded",
        )
    ]
    assert _updated(tasks, checks) == datetime.fromisoformat(_at(70))
    assert _updated(tasks, checks[:6]) == datetime.fromisoformat(_at(50))
    assert _updated(tasks, checks, reports=reports) == datetime.fromisoformat(_at(90))


def test_phase_updated_at_uses_earlier_equal_subject() -> None:
    tasks = [
        _task("t-earlier", "ship", "superseded", 2, effort="gamma"),
        _task("t-later", "ship", "done", 3),
    ]
    checks = [_check("c1", "ship-run", 12, effort="gamma")]
    assert _updated(tasks, checks) == datetime.fromisoformat(_at(12))


def test_batched_check_stamps_stay_in_their_phase() -> None:
    tasks = [
        _task("t-build", "ship", "done", 2),
        _task("t-other", "notes", "done", 3, phase="other", effort="beta"),
    ]
    checks = [
        _check("c-build", "ship-panel", 10),
        _check("c-other", "notes-body", 40, effort="beta"),
    ]
    prepared = _max_check_stamp_by_phase(tasks, checks)
    assert prepared["build"] == datetime.fromisoformat(_at(10))
    assert prepared["other"] == datetime.fromisoformat(_at(40))


def test_phase_updated_at_scales_with_one_owner_lookup() -> None:
    tasks = [_task(f"t-{index}", f"task-{index}", "done", 1) for index in range(400)]
    tasks.append(_task("t-old", "task-0-old", "superseded", 2))
    checks = [
        _check(f"c-{index}-{copy}", f"task-{index}-run-{copy}", 3)
        for index in range(400)
        for copy in range(5)
    ]
    assert _updated(tasks, checks) == datetime.fromisoformat(_at(3))


def test_check_stamps_use_only_eligible_phase_members() -> None:
    tasks = [
        _task("short", "ship", "done", 2),
        _task("early", "ship-ui", "superseded", 3, effort="beta"),
        _task("live", "ship-ui", "done", 4, effort="gamma"),
        _task("late-live", "ship-ui", "done", 5),
        _task("late", "ship-ui", "withdrawn", 6),
        _task("long", "ship-ui-copy", "superseded", 7, effort="delta"),
        _task("other", "ship-ui", "done", 8, phase="other", effort="beta"),
        _task("no-live", "ship-ui", "withdrawn", 9, phase="no-live", effort="beta"),
    ]

    def stamps(subject: str, effort: str) -> dict[str, datetime]:
        return _max_check_stamp_by_phase(tasks, [_check("c", subject, 12, effort=effort)])

    stamp = datetime.fromisoformat(_at(12))
    assert stamps("ship-ui-check", "gamma") == {"build": stamp}
    assert stamps("ship-ui-check", "alpha") == {}
    assert stamps("ship-ui-check", "beta") == {"build": stamp, "other": stamp, "no-live": stamp}
    assert stamps("ship-ui-copy-check", "delta") == {"build": stamp}
