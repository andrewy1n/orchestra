from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

import pytest
from canon_support import create, make_project
from conductor_support import write_policy
from conftest import git

from orchestra.canon.errors import StaleWriteError
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.phases.progress import phase_progress
from orchestra.conductor.phases.workflow import workflow_review
from orchestra.conductor.phases.workflow.workflow import (
    WorkflowRunError,
    next_actions,
    preview_run,
    run_status,
    start_run,
)
from orchestra.conductor.tasks import wave
from orchestra.conductor.tasks.redispatch.task_redispatch import RedispatchError, redispatch
from orchestra.score.planning.phase import current_phase_model
from orchestra.score.workflow.workflow_blockers import human_gates, phase_blockers
from orchestra.score.workflow.workflow_reviews import Authority, Step

EFFORT = "run-effort"
PHASE_BODY = (
    "## Problem\nMeet the contract.\n"
    "## Requirements\nR1: Preserve workflow behavior.\n"
    "## Approach\nUse the reviewed design.\n"
    "## Exit criteria\nVerify the result.\n"
)


def _project(tmp_path: Path, *, autonomy: str = "gated") -> Project:
    project = make_project(tmp_path)
    create(
        project,
        "score:effort",
        EFFORT,
        {"goal": "Workflow", "kind": "deliver", "autonomy": autonomy},
    )
    return project


def _phase(
    project: Project, slug: str, ordinal: int, *, dependencies: list[str] | None = None
) -> Record:
    payload: dict[str, object] = {
        "title": slug,
        "ordinal": ordinal,
        "effort": EFFORT,
        "weight": "light",
    }
    if dependencies is not None:
        payload["depends_on"] = dependencies
    return create(project, "score:phase", slug, payload, PHASE_BODY)


def _plan(project: Project, phase: str) -> None:
    create(
        project,
        "score:work-item",
        f"task-{phase}",
        {
            "title": "Task",
            "phase": phase,
            "kind": "deliver",
            "assignee": "",
            "effort": EFFORT,
            "requirements": ["R1"],
        },
        "## Description\nImplement R1.",
    )
    create(
        project,
        "score:acceptance",
        f"acceptance-{phase}",
        {
            "method": "check",
            "phase": phase,
            "effort": EFFORT,
            "verify_command": "true",
            "requirement": "R1",
        },
    )


def _review(
    project: Project,
    phase: str,
    step: Step,
    authority: Authority = "user-approval",
) -> None:
    artifact = project.resolve("score:phase", phase)
    workflow_review.record_step_review(
        project,
        phase=phase,
        step=step,
        artifact=artifact,
        authority=authority,
        basis="Approved in the test fixture.",
    )


def _ready_through_tasks(project: Project, phase: str) -> None:
    _plan(project, phase)
    _review(project, phase, "spec")
    _review(project, phase, "design")
    _review(project, phase, "tasks")


def _start(project: Project, selector: str, operation: str, *, step: str | None = None) -> Record:
    preview = preview_run(project, EFFORT, selector, operation, step=step)
    return start_run(project, preview)


def test_prepare_waits_for_all_selected_specifications(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _phase(project, "p1", 1)
    _phase(project, "p2", 2)
    _review(project, "p1", "spec")
    run = _start(project, "p1,p2", "prepare")

    actions = next_actions(project, run["subject"])

    assert [(action.phase, action.step) for action in actions] == [("p2", "spec")]


def test_prepare_does_not_wait_for_selected_dependency_to_finish(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _phase(project, "p1", 1)
    _phase(project, "p2", 2, dependencies=["p1"])
    _review(project, "p1", "spec")
    _review(project, "p2", "spec")
    run = _start(project, "p1,p2", "prepare")

    actions = next_actions(project, run["subject"])

    assert [(action.phase, action.step, action.state) for action in actions] == [
        ("p1", "design", "ready"),
        ("p2", "design", "ready"),
    ]


def test_tasks_action_is_ready_before_work_items_exist(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _phase(project, "p1", 1)
    _review(project, "p1", "spec")
    _review(project, "p1", "design")
    run = _start(project, "p1", "phase")

    actions = next_actions(project, run["subject"])

    assert [(action.step, action.state) for action in actions] == [("tasks", "ready")]


def test_deliver_keeps_execute_ready_until_only_held_work_remains(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _phase(project, "p1", 1)
    independent = create(
        project,
        "score:work-item",
        "independent",
        {
            "title": "Independent task",
            "phase": "p1",
            "kind": "deliver",
            "assignee": "",
            "effort": EFFORT,
            "requirements": ["R1"],
        },
        "## Description\nIndependent part of R1.",
    )
    _ready_through_tasks(project, "p1")
    run = _start(project, "p1", "deliver")
    create(
        project,
        "score:continuity-question",
        EFFORT,
        {
            "owner": "user",
            "blocking": True,
            "phase": "p1",
            "scope": "task:task-p1",
            "question": "Which behavior should this task implement?",
        },
    )

    actions = next_actions(project, run["subject"])
    assert [(action.step, action.state) for action in actions] == [("execute", "ready")]

    project.update(independent["id"], transition="in_progress")
    project.update(independent["id"], transition="done")
    actions = next_actions(project, run["subject"])
    assert [(action.step, action.state) for action in actions] == [("execute", "blocked")]
    assert "task-p1" in actions[0].reason


def test_single_step_run_never_advances_to_another_step(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _phase(project, "p1", 1)
    _review(project, "p1", "spec")
    run = _start(project, "p1", "single-step", step="design")

    actions = next_actions(project, run["subject"])

    assert [(action.phase, action.step) for action in actions] == [("p1", "design")]


def test_external_prerequisite_is_reported_without_scope_expansion(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _phase(project, "prerequisite", 1)
    _phase(project, "selected", 2, dependencies=["prerequisite"])
    run = _start(project, "selected", "phase")

    actions = next_actions(project, run["subject"])

    assert run["payload"]["phases"] == ["selected"]
    assert len(actions) == 1
    assert actions[0].state == "blocked"
    assert "prerequisite" in actions[0].reason


def test_resume_uses_first_unfinished_valid_step(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _phase(project, "p1", 1)
    run = _start(project, "p1", "phase")
    _review(project, "p1", "spec")

    status = run_status(project, run["subject"])

    assert status.incomplete is True
    assert [(action.phase, action.step) for action in status.actions] == [("p1", "design")]


def test_deliver_preauthorizes_only_the_selected_task_plans(tmp_path: Path) -> None:
    project = _project(tmp_path, autonomy="gated")
    for ordinal, phase in enumerate(("p1", "p2"), start=1):
        _phase(project, phase, ordinal)
        _plan(project, phase)
        _review(project, phase, "spec")
        _review(project, phase, "design")
    gated = _start(project, "p2", "phase")
    run = _start(project, "p1", "deliver")

    assert [(action.step, action.state) for action in next_actions(project, run["subject"])] == [
        ("execute", "ready")
    ]
    action = next_actions(project, gated["subject"])[0]
    assert (action.step, action.state) == ("tasks", "ready")
    assert "--authority user-approval" in action.brief


@pytest.mark.parametrize("autonomy", ["auto-plan", "auto-phases", "gated"])
def test_preauthorized_plans_require_a_valid_plan_and_respect_other_blockers(
    tmp_path: Path, autonomy: str
) -> None:
    project = _project(tmp_path, autonomy=autonomy)
    _phase(project, "p1", 1)
    _review(project, "p1", "spec")
    _review(project, "p1", "design")
    run = _start(project, "p1", "deliver" if autonomy == "gated" else "phase")

    action = next_actions(project, run["subject"])[0]
    assert (action.step, action.state) == ("tasks", "ready")
    assert "task plan is preapproved" in action.brief
    assert "canon create --type score:continuity-question" not in action.brief
    assert "orchestra workflow review p1 tasks" not in action.brief

    _plan(project, "p1")
    action = next_actions(project, run["subject"])[0]
    assert (action.step, action.state) == ("execute", "ready")
    records = project.records()
    assert not phase_blockers(records, "p1")
    assert not human_gates(records)

    blocker = create(
        project,
        "score:continuity-question",
        EFFORT,
        {"owner": "user", "blocking": True, "phase": "p1", "scope": "implementation"},
        "Which implementation should we use?",
    )
    action = next_actions(project, run["subject"])[0]
    assert (action.step, action.state) == ("execute", "blocked")
    assert [gate.record["id"] for gate in human_gates(project.records())] == [blocker["id"]]


def test_preauthorization_reads_autonomy_from_the_active_effort_record(tmp_path: Path) -> None:
    project = _project(tmp_path, autonomy="gated")
    effort = project.resolve("score:effort", EFFORT)
    project.supersede(effort["id"], payload={"autonomy": "auto-phases"})
    _phase(project, "p1", 1)
    _plan(project, "p1")
    _review(project, "p1", "spec")
    _review(project, "p1", "design")
    run = _start(project, "p1", "phase")

    actions = next_actions(project, run["subject"])

    assert [(action.step, action.state) for action in actions] == [("execute", "ready")]


@pytest.mark.parametrize("resume", [False, True])
def test_deliver_approval_survives_run_supersession_for_the_dispatched_plan(
    tmp_path: Path, resume: bool
) -> None:
    project = _project(tmp_path)
    _phase(project, "p1", 1)
    _plan(project, "p1")
    _review(project, "p1", "spec")
    _review(project, "p1", "design")
    run = _start(project, "p1", "deliver")

    if resume:
        task = project.resolve("score:work-item", "task-p1")
        task = project.update(task["id"], transition="in_progress")
        assert (
            redispatch(project, task["subject"], expected_revision=task["revision"])["payload"].get(
                "attempts"
            )
            == 1
        )
    else:
        assert [task.task for task in wave.start(project, tmp_path, "p1").tasks] == ["task-p1"]
    project.supersede(
        run["id"],
        payload={"operation": "phase", "requested_steps": list(phase_progress.STAGES[:-1])},
    )

    follow_up = _start(project, "p1", "phase")
    assert next_actions(project, follow_up["subject"])[0].step == "execute"
    review = next(
        r for r in project.list("score:step-review") if r["payload"].get("step") == "tasks"
    )
    assert review["payload"].get("authority") == "explicit-delegation"
    assert run["id"] in str(review["payload"].get("basis"))

    task = project.resolve("score:work-item", "task-p1")
    project.update(task["id"], body="## Description\nChanged plan for R1.")
    assert next_actions(project, follow_up["subject"])[0].step == "tasks"


@pytest.mark.parametrize("resume", [False, True])
def test_deliver_dispatch_can_retry_after_a_concurrent_store_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, resume: bool
) -> None:
    project = _project(tmp_path)
    _phase(project, "p1", 1)
    _plan(project, "p1")
    _review(project, "p1", "spec")
    _review(project, "p1", "design")
    _start(project, "p1", "deliver")
    task = project.resolve("score:work-item", "task-p1")
    if resume:
        task = project.update(task["id"], transition="in_progress")
    apply = Project.apply_at_snapshot

    def apply_after_concurrent_write(
        target: Project, operations: Iterable[JsonObject], token: str
    ) -> None:
        effort = target.resolve("score:effort", EFFORT)
        target.supersede(effort["id"], payload={"goal": "Updated concurrently"})
        apply(target, operations, token)

    with monkeypatch.context() as patch:
        patch.setattr(Project, "apply_at_snapshot", apply_after_concurrent_write)
        if resume:
            with pytest.raises(RedispatchError, match="retry"):
                redispatch(project, task["subject"], expected_revision=task["revision"])
        else:
            with pytest.raises(wave.WaveError, match="Retry `orchestra wave start`"):
                wave.start(project, tmp_path, "p1")

    assert project.get(task["id"]) == task
    assert not any(r["payload"].get("step") == "tasks" for r in project.list("score:step-review"))
    if resume:
        redispatch(project, task["subject"], expected_revision=task["revision"])
    else:
        wave.start(project, tmp_path, "p1")
    assert any(r["payload"].get("step") == "tasks" for r in project.list("score:step-review"))


def test_deliver_refuses_an_open_plan_review_without_altering_it(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _phase(project, "p1", 1)
    question = create(
        project,
        "score:continuity-question",
        EFFORT,
        {"owner": "user", "blocking": True, "scope": "plan-review:p1"},
        "Review the phase plan.",
    )
    before = project.records()

    with pytest.raises(WorkflowRunError, match=question["id"]):
        _start(project, "p1", "deliver")

    assert project.records() == before
    assert [gate.record["id"] for gate in human_gates(before)] == [question["id"]]
    assert [blocker.record["id"] for blocker in phase_blockers(before, "p1")] == [question["id"]]
    effort = project.resolve("score:effort", EFFORT)
    project.supersede(effort["id"], payload={"autonomy": "auto-plan"})
    run = _start(project, "p1", "phase")
    assert next_actions(project, run["subject"])[0].state == "blocked"


@pytest.mark.parametrize("different_owner", [False, True])
def test_inconsistent_plan_review_scope_does_not_dismiss_the_question(
    tmp_path: Path, different_owner: bool
) -> None:
    project = _project(tmp_path)
    _phase(project, "p1", 1)
    _phase(project, "p2", 2)
    owner = "other-effort" if different_owner else EFFORT
    if different_owner:
        create(project, "score:effort", owner, {"goal": "Other effort", "kind": "deliver"})
        create(
            project,
            "score:phase",
            "other-phase",
            {"title": "Other phase", "ordinal": 1, "effort": owner},
        )
    payload = {"owner": "user", "blocking": True, "scope": "plan-review:p1"}
    if not different_owner:
        payload["phase"] = "p2"
    question = create(project, "score:continuity-question", owner, payload, "Review the plan.")
    _start(project, "p1", "deliver")

    records = project.records()
    assert not phase_blockers(records, "p1")
    blocked = "other-phase" if different_owner else "p2"
    assert [blocker.record["id"] for blocker in phase_blockers(records, blocked)] == [
        question["id"]
    ]
    assert [gate.record["id"] for gate in human_gates(records)] == [question["id"]]


def test_starting_run_does_not_grant_merge_approval(tmp_path: Path) -> None:
    project = _project(tmp_path)
    phase = _phase(project, "p1", 1)

    run = _start(project, "p1", "phase")

    assert run["record_type"] == "score:run"
    assert project.get(phase["id"])["lifecycle_state"] == "planned"
    assert not [r for r in project.records() if r["record_type"] == "score:step-review"]


def test_required_read_and_check_failures_remain_failures(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _phase(project, "p1", 1)
    _ready_through_tasks(project, "p1")
    task = project.resolve("score:work-item", "task-p1")
    project.update(task["id"], record_type="score:work-item", transition="in_progress")
    project.update(task["id"], record_type="score:work-item", transition="done")
    create(
        project,
        "conductor:execution-report",
        "task-p1",
        {
            "work_item": task["subject"],
            "result": "fail",
            "verdict": "fail",
            "revision": "deadbeef",
            "effort": EFFORT,
        },
    )
    run = _start(project, "p1", "phase")

    actions = next_actions(project, run["subject"])

    assert actions[0].step == "execute"
    assert actions[0].state == "blocked"
    assert "fail" in actions[0].reason
    with pytest.raises(WorkflowRunError, match="missing"):
        next_actions(project, "missing-run")


def test_serial_phase_verification_does_not_require_integration_report(tmp_path: Path) -> None:
    project = _project(tmp_path)
    phase = _phase(project, "p1", 1)
    _ready_through_tasks(project, "p1")
    task = project.resolve("score:work-item", "task-p1")
    acceptance = project.resolve("score:acceptance", "acceptance-p1")
    project.update(task["id"], record_type="score:work-item", transition="in_progress")
    project.update(task["id"], record_type="score:work-item", transition="done")
    create(
        project,
        "conductor:execution-report",
        "task-p1",
        {
            "work_item": task["subject"],
            "result": "pass",
            "verdict": "pass",
            "revision": "deadbeef",
            "effort": EFFORT,
        },
    )
    create(
        project,
        "tuner:check-run",
        "acceptance-p1",
        {
            "criterion_id": acceptance["id"],
            "result": "pass",
            "revision": "deadbeef",
            "method": "check",
            "signed_by": "",
            "effort": EFFORT,
        },
    )
    project.update(phase["id"], record_type="score:phase", transition="in_progress")
    project.update(phase["id"], record_type="score:phase", transition="done")
    run = _start(project, "p1", "phase")

    status = run_status(project, run["subject"])

    assert status.complete is True


def _integration(project: Project) -> str:
    records = project.records()
    phase = current_phase_model("p1", records)
    assert phase is not None
    return phase_progress.integration_state(records, phase)


def test_parallel_implementation_wave_needs_integration_report_at_verification(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    _phase(project, "p1", 1)
    _review(project, "p1", "spec")
    _review(project, "p1", "design")
    for subject in ("task-a", "task-b"):
        create(
            project,
            "score:work-item",
            subject,
            {
                "title": subject,
                "phase": "p1",
                "kind": "deliver",
                "assignee": "",
                "effort": EFFORT,
                "requirements": ["R1"],
            },
            "## Description\nImplement R1.",
        )
    acceptance = create(
        project,
        "score:acceptance",
        "acceptance-p1",
        {
            "method": "check",
            "phase": "p1",
            "effort": EFFORT,
            "verify_command": "true",
            "requirement": "R1",
        },
    )
    _review(project, "p1", "tasks")
    for subject in ("task-a", "task-b"):
        task = project.resolve("score:work-item", subject)
        project.update(task["id"], record_type="score:work-item", transition="in_progress")
        project.update(task["id"], record_type="score:work-item", transition="done")
        create(
            project,
            "conductor:execution-report",
            subject,
            {
                "work_item": subject,
                "result": "pass",
                "verdict": "pass",
                "revision": "deadbeef",
                "effort": EFFORT,
            },
        )
    create(
        project,
        "tuner:check-run",
        "acceptance-p1",
        {
            "criterion_id": acceptance["id"],
            "result": "pass",
            "revision": "deadbeef",
            "method": "check",
            "signed_by": "",
            "effort": EFFORT,
        },
    )
    run = _start(project, "p1", "phase")

    action = next_actions(project, run["subject"])[0]
    assert (action.step, action.state) == ("verify", "ready")
    assert _integration(project) == "missing"

    create(
        project,
        "conductor:integration-report",
        "p1-integration",
        {"phase": "p1", "effort": EFFORT, "result": "pass", "revision": "deadbeef"},
        "## Interfaces\nReviewed.\n## Assumptions\nReviewed.\n"
        "## Invariants\nReviewed.\n## Conflicts\nNone.",
    )

    assert _integration(project) == "passing"


def _phase_worktree(project: Project) -> Path:
    return project.project_root / ".worktrees" / "p1"


def _checkout_phase_worktree(project: Project) -> str:
    root = project.project_root
    git(root, "branch", "-M", "main")
    worktree = _phase_worktree(project)
    added = git(root, "worktree", "add", "-q", str(worktree), "HEAD")
    assert added.returncode == 0, added.stderr
    return _phase_head(project)


def _phase_head(project: Project) -> str:
    resolved = git(_phase_worktree(project), "rev-parse", "HEAD")
    assert resolved.returncode == 0, resolved.stderr
    return resolved.stdout.strip()


def _landing_phase(project: Project, heading: str = "## Landing") -> None:
    write_policy(project.project_root)
    head = _checkout_phase_worktree(project)
    create(
        project,
        "score:phase",
        "p1",
        {"title": "p1", "ordinal": 1, "effort": EFFORT, "weight": "light"},
        PHASE_BODY + f"{heading}\nBranch phase/p1.\n",
    )
    _plan(project, "p1")
    create(
        project,
        "score:work-item",
        "verify-p1",
        {
            "title": "Verify",
            "phase": "p1",
            "kind": "deliver",
            "assignee": "",
            "effort": EFFORT,
            "requirements": ["R1"],
            "depends_on": ["task-p1"],
        },
        "## Description\nVerify R1.",
    )
    for step in ("spec", "design", "tasks"):
        _review(project, "p1", step)
    for subject in ("task-p1", "verify-p1"):
        task = project.resolve("score:work-item", subject)
        project.update(task["id"], record_type="score:work-item", transition="in_progress")
        project.update(task["id"], record_type="score:work-item", transition="done")
        create(
            project,
            "conductor:execution-report",
            subject,
            {
                "work_item": subject,
                "result": "pass",
                "verdict": "pass",
                "revision": "deadbeef",
                "effort": EFFORT,
            },
        )
    acceptance = project.resolve("score:acceptance", "acceptance-p1")
    create(
        project,
        "tuner:check-run",
        "acceptance-p1",
        {
            "criterion_id": acceptance["id"],
            "result": "pass",
            "revision": head,
            "method": "check",
            "runner": "orchestra",
            "signed_by": "",
            "effort": EFFORT,
        },
    )


def _review_at_head(project: Project) -> None:
    create(
        project,
        "tuner:check-run",
        "p1-review",
        {
            "criterion_id": "p1-review",
            "result": "pass",
            "revision": _phase_head(project),
            "method": "review",
            "evidence_kind": "review",
            "signed_by": "",
            "effort": EFFORT,
        },
    )


def _proof_packet(project: Project) -> None:
    create(
        project,
        "conductor:proof-packet",
        "p1",
        {
            "phase": "p1",
            "effort": EFFORT,
            "revision": _phase_head(project),
            "base": "abc",
            "kind": "claims",
        },
    )


def _landing(project: Project, head_sha: str) -> None:
    create(
        project,
        "conductor:landing",
        "p1",
        {"phase": "p1", "number": 1, "url": "u", "head_sha": head_sha, "result": "success"},
    )


def test_verify_stays_pending_without_review_and_proof_evidence(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _landing_phase(project)
    run = _start(project, "p1", "deliver")

    action = next_actions(project, run["subject"])[0]

    assert (action.step, action.state) == ("verify", "ready")
    assert run_status(project, run["subject"]).complete is False


def test_land_is_next_once_the_gate_and_proof_packet_hold(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _landing_phase(project)
    _review_at_head(project)
    _proof_packet(project)
    run = _start(project, "p1", "deliver")

    action = next_actions(project, run["subject"])[0]

    assert (action.step, action.state) == ("land", "ready")


def test_land_stays_pending_when_the_landing_is_not_at_the_proof_head(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _landing_phase(project)
    _review_at_head(project)
    _proof_packet(project)
    _landing(project, "stale")
    run = _start(project, "p1", "deliver")

    assert run_status(project, run["subject"]).complete is False


def test_land_completes_at_a_successful_landing_at_the_proof_head(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _landing_phase(project)
    _review_at_head(project)
    _proof_packet(project)
    _landing(project, _phase_head(project))
    run = _start(project, "p1", "deliver")

    assert run_status(project, run["subject"]).complete is True


def test_a_landing_heading_with_extra_spaces_still_requires_a_landing(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _landing_phase(project, "##  Landing")
    _review_at_head(project)
    _proof_packet(project)
    run = _start(project, "p1", "deliver")

    action = next_actions(project, run["subject"])[0]

    assert (action.step, action.state) == ("land", "ready")


def test_an_unrelated_landing_notes_heading_is_not_a_landing_section(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _landing_phase(project, "## Landing notes")
    run = _start(project, "p1", "deliver")

    action = next_actions(project, run["subject"])[0]

    assert (action.step, action.state) == ("verify", "ready")


def test_runs_stored_before_the_land_step_stay_readable(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _phase(project, "p1", 1)
    create(
        project,
        "score:run",
        "old-deliver",
        {
            "effort": EFFORT,
            "operation": "deliver",
            "phases": ["p1"],
            "requested_steps": ["tasks", "execute", "verify"],
            "definition_version": "1",
        },
    )
    create(
        project,
        "score:run",
        "old-phase",
        {
            "effort": EFFORT,
            "operation": "phase",
            "phases": ["p1"],
            "requested_steps": ["spec", "design", "tasks", "execute", "verify"],
            "definition_version": "1",
        },
    )

    assert next_actions(project, "old-deliver")[0].step == "tasks"
    assert next_actions(project, "old-phase")[0].step == "spec"


def test_any_unfinished_required_step_keeps_run_incomplete(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _phase(project, "p1", 1)
    run = _start(project, "p1", "phase")

    status = run_status(project, run["subject"])

    assert status.incomplete is True
    assert status.complete is False


def test_unknown_custom_playbook_is_rejected_before_writes(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _phase(project, "p1", 1)
    before = project.records()

    with pytest.raises(WorkflowRunError, match="unsupported"):
        preview_run(project, EFFORT, "p1", "custom-playbook")

    assert project.records() == before


def test_start_run_rejects_a_changed_preview_snapshot(tmp_path: Path) -> None:
    project = _project(tmp_path)
    phase = _phase(project, "p1", 1)
    preview = preview_run(project, EFFORT, "p1", "phase")
    project.update(phase["id"], record_type="score:phase", body=PHASE_BODY + "\nChanged.")

    with pytest.raises(StaleWriteError, match="changed since the snapshot"):
        start_run(project, preview)
