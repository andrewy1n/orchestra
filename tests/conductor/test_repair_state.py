from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from orchestra.canon.errors import RecordShapeError
from orchestra.canon.project import Project, open_store
from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.phases.progress.repair_state import (
    STAGES,
    RepairStage,
    repair_stage,
    repair_stages,
)
from orchestra.conductor.verification.repair_proof import record_proof
from orchestra.conductor.verification.repair_records import open_repair, sign_off
from orchestra.score.planning.repair import Repair, read_repair
from orchestra.tuner.meta.regression_replay import RegressionReplay, RunResult

PHASE_BODY = "## Problem\n\nWrong.\n\n## Approach\n\nFix.\n\n## Exit criteria\n\nRight."
TEST = "tests/test_add.py::test_add"
HEAD = "a" * 40


@pytest.fixture
def project(store: Path) -> Project:
    project = open_store(store)
    project.create(record_type="score:effort", subject="workflow", payload={"goal": "Work"})
    return project


def _failed_run(project: Project) -> str:
    return project.create(
        record_type="tuner:check-run",
        subject="repair:wrong-result",
        payload={
            "criterion_id": "repair:wrong-result",
            "revision": HEAD,
            "effort": "workflow",
            "method": "check",
            "signed_by": "t",
            "result": "fail",
        },
    )["id"]


def _repair(
    project: Project, slug: str = "wrong-result", *, repro: bool = True, **extra: str
) -> Repair:
    fields: JsonObject = {"effort": "workflow", **extra}
    if repro:
        fields["repro"] = _failed_run(project)
    open_repair(
        project,
        slug,
        title=slug,
        source=str(fields.pop("source", "manual")),
        observed="Zero.",
        expected="One.",
        fields=fields,
    )
    record = project.find("score:repair", slug)
    assert record is not None
    return read_repair(record)


def _phase(project: Project, repairs: list[str], state: str | None = None) -> Record:
    phase = project.create(
        record_type="score:phase",
        subject="fix",
        payload={"title": "Fix", "ordinal": 1, "effort": "workflow", "repairs": [*repairs]},
        body=PHASE_BODY,
    )
    if state is not None:
        phase = project.update(phase["id"], transition=state)
    return phase


def _land(project: Project, head: str = HEAD) -> None:
    project.create(
        record_type="conductor:landing",
        subject="fix",
        payload={
            "phase": "fix",
            "effort": "workflow",
            "number": 7,
            "url": "https://github.com/o/r/pull/7",
            "head_sha": head,
            "result": "success",
        },
    )


def _stage(project: Project, repair: Repair) -> RepairStage:
    return repair_stage(repair, project.records())


def test_every_stage_has_a_name() -> None:
    assert STAGES == ("needs-you", "needs-repro", "ready", "fixing", "closed")


def test_a_repair_without_a_repro_needs_one(project: Project) -> None:
    repair = _repair(project, repro=False)

    state = _stage(project, repair)

    assert (state.stage, state.phase, state.proof_failure) == ("needs-repro", None, None)


def test_an_approved_exception_stands_in_for_a_repro(project: Project) -> None:
    repair = _repair(project, repro=False, exception="no repro", exception_approved_by="Pat")

    assert _stage(project, repair).stage == "ready"


def test_a_repair_with_a_repro_and_no_started_phase_is_ready_to_fix(project: Project) -> None:
    repair = _repair(project)
    _phase(project, ["wrong-result"])

    state = _stage(project, repair)

    assert (state.stage, state.phase) == ("ready", "fix")


def test_a_repair_in_a_started_phase_is_being_fixed(project: Project) -> None:
    repair = _repair(project, regression_test=TEST)
    _phase(project, ["wrong-result"], "in_progress")

    assert _stage(project, repair).stage == "fixing"


def test_a_failed_latest_proof_is_reported_beside_the_stage(project: Project) -> None:
    repair = _repair(project, regression_test=TEST)
    _phase(project, ["wrong-result"], "in_progress")
    replay = RegressionReplay(
        TEST,
        "c" * 40,
        HEAD,
        RunResult("passed", "ok"),
        RunResult("passed", "ok"),
        "passes-on-base",
    )
    record_proof(
        project, phase="fix", effort="workflow", repair="wrong-result", replay=replay, duration_s=1
    )

    state = _stage(project, repair)

    assert state.stage == "fixing"
    assert state.proof_failure is not None
    assert state.proof_failure.startswith("passes-on-base")


def test_a_closed_repair_is_closed_and_shows_no_proof_failure(project: Project) -> None:
    repair = _repair(project)
    resolved = project.update(
        repair.record["id"],
        payload={"resolution": "wont-fix", "resolution_reason": "Not worth it"},
    )

    state = _stage(project, read_repair(resolved))

    assert (state.stage, state.reason, state.proof_failure) == ("closed", "wont-fix", None)


def test_a_pending_sign_off_needs_you_until_a_person_signs(project: Project) -> None:
    from orchestra.conductor.phases.progress.attention import repair_needs_items

    repair = _repair(project, proof="visual")
    _phase(project, ["wrong-result"], "in_progress")
    assert _stage(project, repair).stage == "fixing"
    _land(project)

    pending = _stage(project, repair)
    items = repair_needs_items(project.records(), project.project_root)
    assert [(item.phase, item.text) for item in items] == [("fix", pending.reason)]
    sign_off(project, "wrong-result", phase="fix", revision=HEAD, signed_by="Pat")
    signed = _stage(project, repair)

    assert (pending.stage, signed.stage) == ("needs-you", "fixing")
    assert "sign-off" in pending.reason
    assert repair_needs_items(project.records(), project.project_root) == []


def test_a_sign_off_of_an_older_head_does_not_cover_the_new_one(project: Project) -> None:
    repair = _repair(project, proof="visual")
    _phase(project, ["wrong-result"], "in_progress")
    sign_off(project, "wrong-result", phase="fix", revision=HEAD, signed_by="Pat")
    _land(project, "b" * 40)

    assert _stage(project, repair).stage == "needs-you"


def test_an_unapproved_exception_needs_you(project: Project) -> None:
    repair = replace(
        _repair(project, repro=False), exception="no repro", exception_approved_by=None
    )

    state = _stage(project, repair)

    assert state.stage == "needs-you"
    assert "exception" in state.reason


def test_a_merged_phase_that_left_the_repair_open_needs_you(project: Project) -> None:
    repair = _repair(project, regression_test=TEST)
    _phase(project, ["wrong-result"], "in_progress")
    project.update(project.resolve("score:phase", "fix")["id"], transition="done")

    state = _stage(project, repair)

    assert state.stage == "needs-you"
    assert "merged" in state.reason


def test_a_repair_that_waits_for_its_check_on_main_is_still_being_fixed(project: Project) -> None:
    repair = _repair(project, repro=False, exception="no repro", exception_approved_by="Pat")
    waiting = project.update(
        repair.record["id"], payload={"merge_commit": "d" * 40, "source": "check:unit"}
    )
    _phase(project, ["wrong-result"], "in_progress")
    project.update(project.resolve("score:phase", "fix")["id"], transition="done")

    state = _stage(project, read_repair(waiting))

    assert state.stage == "fixing"
    assert "unit" in state.reason


def test_all_stages_are_read_through_one_function(project: Project) -> None:
    _repair(project, "no-repro", repro=False)
    _repair(project, "has-repro")

    stages = repair_stages(project.records())

    assert {slug: state.stage for slug, state in stages.items()} == {
        "no-repro": "needs-repro",
        "has-repro": "ready",
    }


def test_an_unreadable_repair_raises_an_error_that_names_it(project: Project) -> None:
    repair = _repair(project)
    broken = {**repair.record, "payload": {}}

    with pytest.raises(RecordShapeError, match=repair.record["id"]):
        repair_stages([Record(**broken)])
