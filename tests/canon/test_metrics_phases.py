from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from canon_support import create, make_project
from record_readers.plant import plant

from orchestra.canon import check_run
from orchestra.canon.backend import Backend
from orchestra.canon.check_run import CheckResult
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, Record
from orchestra.metrics import ops
from orchestra.metrics.phases import PhaseRow, build_phase_rows

SPEC_BODY = (
    "## Requirements\n\nR1: One.\n\n## Acceptance criteria\n\nx\n\n## Constraints\n\nx\n\n"
    "## Non-goals\n\nx\n\n## Invariants\n\nx\n\n## Assumptions\n\nx"
)


class Clock:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.value = "2026-11-01T00:00:00+00:00"
        monkeypatch.setattr("orchestra.canon.record.now", lambda: self.value)

    def at(self, value: str) -> None:
        self.value = value


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    return Clock(monkeypatch)


def _phase(
    project: Project,
    name: str,
    effort: str,
    *,
    weight: str | None = "light",
    tasks: int = 0,
    done: bool = True,
) -> None:
    payload: JsonObject = {"title": name, "ordinal": 1, "effort": effort}
    if weight is not None:
        payload["weight"] = weight
    record = create(project, "score:phase", name, payload)
    for index in range(tasks):
        create(
            project,
            "score:work-item",
            f"{name}-t{index}",
            {
                "title": "t",
                "phase": name,
                "kind": "deliver",
                "assignee": "",
                "effort": effort,
                "requirements": ["R1"],
            },
            "## Description\n\nR1: One.\n\n## Approach\n\nDo.",
        )
    if done:
        project.update(record["id"], record_type="score:phase", transition="in_progress")
        project.update(record["id"], record_type="score:phase", transition="done")


def _specification(project: Project, phase: str, effort: str) -> None:
    plant(
        project,
        "score:specification",
        phase,
        {"weight": "full", "phase": phase, "effort": effort, "requirements": ["R1"]},
        SPEC_BODY,
    )


def _landing(project: Project, phase: str) -> None:
    create(
        project,
        "conductor:landing",
        phase,
        {"phase": phase, "number": 1, "url": "u", "head_sha": "abc", "result": "success"},
    )


def _proof(project: Project, phase: str, effort: str) -> None:
    create(
        project,
        "conductor:proof-packet",
        phase,
        {"phase": phase, "effort": effort, "revision": "abc", "base": "def", "kind": "mixed"},
    )


def _check_run(project: Project, phase: str, effort: str) -> None:
    create(
        project,
        "tuner:check-run",
        f"{phase}-check",
        {
            "phase": "p",
            "criterion_id": f"{phase}-check",
            "revision": "abc",
            "result": "pass",
            "effort": effort,
            "method": "check",
            "signed_by": "",
        },
        "ok",
    )


def _run(
    project: Project, subject: str, result: str, method: str = "check", criterion: str = ""
) -> None:
    create(
        project,
        "tuner:check-run",
        subject,
        {
            "phase": "p",
            "criterion_id": criterion or subject,
            "revision": "abc",
            "result": result,
            "effort": "ef",
            "method": method,
            "signed_by": "",
        },
        "ok",
    )


def _repair(project: Project, phase: str, cause: str) -> None:
    plant(
        project,
        "conductor:repair-link",
        f"fix-{phase}-{cause}",
        {"fix": "f", "cause": cause, "phase": phase},
    )


def _question(project: Project, phase: str, answer: str) -> None:
    payload = {"owner": "o", "blocking": False, "scope": "s", "phase": phase}
    if answer:
        payload["answer"] = answer
    plant(project, "score:continuity-question", f"q-{phase}-{answer or 'open'}", payload)


def _report(project: Project, work_item: str) -> None:
    create(
        project,
        "conductor:execution-report",
        work_item,
        {"work_item": work_item, "result": "pass", "verdict": "pass", "revision": "abc"},
        "evidence: ok",
    )


def _several_phases(tmp_path: Path, clock: Clock, copies: int = 1) -> Project:
    project = _world(tmp_path)
    for copy in range(copies):
        suffix = "" if copy == 0 else f"{copy}"
        clock.at("2026-11-01T00:00:00+00:00")
        _phase(project, f"ph{suffix}", "ef", weight="full", tasks=1)
        _phase(project, f"ph{suffix}-a", "ef", weight="light", tasks=2)
        _phase(project, f"ph{suffix}-b", "other", weight="full", tasks=3)
        _phase(project, f"ph{suffix}-c", "ef", weight=None, tasks=0)
        _phase(project, f"ph{suffix}-open", "ef", tasks=1, done=False)
        clock.at("2026-11-02T00:00:00+00:00")
        _specification(project, f"ph{suffix}", "ef")
        _specification(project, f"ph{suffix}-a", "ef")
        clock.at("2026-11-03T00:00:00+00:00")
        _specification(project, f"ph{suffix}-b", "other")
        _run(project, f"ph{suffix}-review", "pass", "review")
        _landing(project, f"ph{suffix}")
        clock.at("2026-11-04T00:00:00+00:00")
        _run(project, f"ph{suffix}-a-c1", "pass")
        _run(project, f"ph{suffix}-a-c2", "fail")
        _run(project, f"ph{suffix}-a-review", "fail", "review")
        _run(project, f"ph{suffix}-a-review", "pass", "review")
        _report(project, f"ph{suffix}-a-t0")
        _repair(project, f"ph{suffix}-a", "spec-gap")
        _repair(project, f"ph{suffix}-a", "verification-miss")
        _repair(project, f"ph{suffix}-a", "spec-gap")
        _question(project, f"ph{suffix}-a", "yes")
        _question(project, f"ph{suffix}-a", "")
        _landing(project, f"ph{suffix}-a")
        clock.at("2026-11-06T00:00:00+00:00")
        _run(project, f"ph{suffix}-b-review", "pass", "review")
        clock.at("2026-11-07T00:00:00+00:00")
        _proof(project, f"ph{suffix}-b", "other")
        clock.at("2026-11-08T00:00:00+00:00")
        _run(project, f"ph{suffix}-c-x", "fail")
    return project


def _row(rows: list[PhaseRow], phase: str) -> PhaseRow:
    return next(r for r in rows if r.phase == phase)


def _world(tmp_path: Path) -> Project:
    project = make_project(tmp_path)
    create(project, "score:effort", "ef", {"goal": "g", "kind": "deliver"})
    create(project, "score:effort", "other", {"goal": "g", "kind": "deliver"})
    return project


def test_effort_weight_tasks_are_given_for_each_done_phase(tmp_path: Path) -> None:
    project = _world(tmp_path)
    _phase(project, "ph-a", "ef", weight="light", tasks=2)
    _phase(project, "ph-b", "other", weight="full", tasks=3)
    rows = build_phase_rows(tmp_path)
    a, b = _row(rows, "ph-a"), _row(rows, "ph-b")
    assert (a.effort, a.weight, a.tasks) == ("ef", "light", 2)
    assert (b.effort, b.weight, b.tasks) == ("other", "full", 3)


def test_effort_weight_tasks_skip_phases_that_are_not_done(tmp_path: Path) -> None:
    project = _world(tmp_path)
    _phase(project, "ph-a", "ef", tasks=1)
    _phase(project, "ph-open", "ef", tasks=1, done=False)
    assert [r.phase for r in build_phase_rows(tmp_path)] == ["ph-a"]


def test_effort_weight_tasks_filter_by_effort(tmp_path: Path) -> None:
    project = _world(tmp_path)
    _phase(project, "ph-a", "ef", tasks=1)
    _phase(project, "ph-b", "other", tasks=1)
    assert [r.phase for r in build_phase_rows(tmp_path, effort="other")] == ["ph-b"]


def test_landing_time_comes_from_the_landing_record_first(tmp_path: Path, clock: Clock) -> None:
    project = _world(tmp_path)
    _phase(project, "ph-a", "ef")
    clock.at("2026-11-02T00:00:00+00:00")
    _check_run(project, "ph-a", "ef")
    clock.at("2026-11-03T00:00:00+00:00")
    _proof(project, "ph-a", "ef")
    clock.at("2026-11-04T00:00:00+00:00")
    _landing(project, "ph-a")
    row = _row(build_phase_rows(tmp_path), "ph-a")
    assert row.landing_source == "conductor:landing"
    assert row.landing_time == "2026-11-04T00:00:00+00:00"


def test_landing_time_falls_back_to_the_proof_packet(tmp_path: Path, clock: Clock) -> None:
    project = _world(tmp_path)
    _phase(project, "ph-a", "ef")
    clock.at("2026-11-02T00:00:00+00:00")
    _check_run(project, "ph-a", "ef")
    clock.at("2026-11-03T00:00:00+00:00")
    _proof(project, "ph-a", "ef")
    row = _row(build_phase_rows(tmp_path), "ph-a")
    assert row.landing_source == "conductor:proof-packet"
    assert row.landing_time == "2026-11-03T00:00:00+00:00"


def test_landing_time_falls_back_to_the_last_check_run(tmp_path: Path, clock: Clock) -> None:
    project = _world(tmp_path)
    _phase(project, "ph-a", "ef")
    clock.at("2026-11-02T00:00:00+00:00")
    _check_run(project, "ph-a", "ef")
    clock.at("2026-11-05T00:00:00+00:00")
    create(
        project,
        "tuner:check-run",
        "ph-a-later",
        {
            "phase": "p",
            "criterion_id": "ph-a-later",
            "revision": "abc",
            "result": "pass",
            "effort": "ef",
            "method": "check",
            "signed_by": "",
        },
        "ok",
    )
    row = _row(build_phase_rows(tmp_path), "ph-a")
    assert row.landing_source == "tuner:check-run"
    assert row.landing_time == "2026-11-05T00:00:00+00:00"


def test_null_with_reason_when_the_phase_has_no_landing_source(tmp_path: Path) -> None:
    project = _world(tmp_path)
    _phase(project, "ph-a", "ef")
    row = _row(build_phase_rows(tmp_path), "ph-a")
    assert row.landing_time is None
    assert row.landing_source is None
    assert row.missing["landing_time"]
    assert row.elapsed_seconds is None
    assert row.missing["elapsed_seconds"]


def test_null_with_reason_when_the_phase_has_no_specification(tmp_path: Path, clock: Clock) -> None:
    project = _world(tmp_path)
    _phase(project, "ph-a", "ef")
    clock.at("2026-11-02T00:00:00+00:00")
    _landing(project, "ph-a")
    row = _row(build_phase_rows(tmp_path), "ph-a")
    assert row.landing_time == "2026-11-02T00:00:00+00:00"
    assert row.elapsed_seconds is None
    assert row.missing["elapsed_seconds"]
    assert "landing_time" not in row.missing


def test_null_with_reason_when_the_weight_is_unset(tmp_path: Path) -> None:
    project = _world(tmp_path)
    _phase(project, "ph-a", "ef", weight=None)
    row = _row(build_phase_rows(tmp_path), "ph-a")
    assert row.weight is None
    assert row.missing["weight"]


def test_rows_of_a_store_with_several_phases_match_fixed_values(
    tmp_path: Path, clock: Clock
) -> None:
    _several_phases(tmp_path, clock)
    assert sorted(build_phase_rows(tmp_path), key=lambda row: row.phase) == [
        PhaseRow(
            phase="ph",
            effort="ef",
            weight="full",
            tasks=1,
            landing_time="2026-11-03T00:00:00+00:00",
            landing_source="conductor:landing",
            elapsed_seconds=86400.0,
            review_rounds=1,
            failed_check_runs=3,
            human_decisions=0,
            repairs_by_cause={},
            operations_per_task=13.0,
            missing={},
        ),
        PhaseRow(
            phase="ph-a",
            effort="ef",
            weight="light",
            tasks=2,
            landing_time="2026-11-04T00:00:00+00:00",
            landing_source="conductor:landing",
            elapsed_seconds=172800.0,
            review_rounds=2,
            failed_check_runs=2,
            human_decisions=1,
            repairs_by_cause={"spec-gap": 2, "verification-miss": 1},
            operations_per_task=8.5,
            missing={},
        ),
        PhaseRow(
            phase="ph-b",
            effort="other",
            weight="full",
            tasks=3,
            landing_time="2026-11-07T00:00:00+00:00",
            landing_source="conductor:proof-packet",
            elapsed_seconds=345600.0,
            review_rounds=1,
            failed_check_runs=0,
            human_decisions=0,
            repairs_by_cause={},
            operations_per_task=3.0,
            missing={},
        ),
        PhaseRow(
            phase="ph-c",
            effort="ef",
            weight=None,
            tasks=0,
            landing_time="2026-11-08T00:00:00+00:00",
            landing_source="tuner:check-run",
            elapsed_seconds=None,
            review_rounds=0,
            failed_check_runs=1,
            human_decisions=0,
            repairs_by_cause={},
            operations_per_task=None,
            missing={
                "weight": "the phase record has no weight",
                "elapsed_seconds": "the phase has no specification record",
                "operations_per_task": "the phase has no tasks",
            },
        ),
    ]


def _count_reads(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    counts = {"records": 0, "chains": 0, "parses": 0}
    records = Project.records
    open_backend = ops.open_backend
    parse = check_run._result

    def counted_records(self: Project) -> list[Record]:
        counts["records"] += 1
        return records(self)

    def counted_backend(path: Path, *, read_only: bool = False) -> Backend:
        counts["chains"] += 1
        return open_backend(path, read_only=read_only)

    def counted_parse(record: Record, payload: JsonObject) -> CheckResult:
        counts["parses"] += 1
        return parse(record, payload)

    monkeypatch.setattr(Project, "records", counted_records)
    monkeypatch.setattr(ops, "open_backend", counted_backend)
    monkeypatch.setattr(check_run, "_result", counted_parse)
    return counts


@pytest.mark.parametrize("copies", [1, 3])
def test_store_reads_and_check_run_parses_do_not_grow_with_the_done_phases(
    tmp_path: Path, clock: Clock, monkeypatch: pytest.MonkeyPatch, copies: int
) -> None:
    project = _several_phases(tmp_path, clock, copies)
    check_runs = len(project.list("tuner:check-run"))
    counts = _count_reads(monkeypatch)
    assert len(build_phase_rows(tmp_path)) == 4 * copies
    assert counts == {"records": 1, "chains": 1, "parses": check_runs}
