from __future__ import annotations

import sys

from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.verification.levels.approve_gate import run_approve_gate
from orchestra.score.planning.analyze import task_plan_error
from orchestra.score.planning.effort import current_effort
from orchestra.score.planning.phase import Phase
from orchestra.score.workflow.workflow_reviews import (
    WorkflowReviewError,
    deliver_run_for_task_plan,
    step_input_fingerprint,
    step_readiness,
    step_review_operation,
)


def gated_task_plan_review(
    project: Project, records: list[Record], phase: Phase, token: str
) -> tuple[JsonObject, ...]:
    review = _task_plan_review(records, phase)
    if review is None:
        return ()
    gate = run_approve_gate(
        project, records, phase=phase.subject, effort=phase.effort, step="tasks"
    )
    if gate.blocking:
        project.apply_at_snapshot(gate.check_runs, token)
        raise WorkflowReviewError(f"blocking checks refuse the review: {', '.join(gate.blocking)}")
    for failure in gate.advisory:
        print(f"warning: advisory check {failure}", file=sys.stderr)
    return (*gate.check_runs, review)


def _task_plan_review(records: list[Record], phase: Phase) -> JsonObject | None:
    run = deliver_run_for_task_plan(records, phase.subject, phase.effort)
    if run is None:
        return None
    effort = current_effort(records, phase.effort)
    if effort is not None and effort.autonomy in ("auto-plan", "auto-phases"):
        return None
    if step_readiness(records, phase.subject, "tasks").status == "ready":
        return None
    sources: list[Record] = []
    for step in ("spec", "design"):
        readiness = step_readiness(records, phase.subject, step)
        if readiness.status != "ready" or readiness.review is None:
            raise WorkflowReviewError(f"task plan requires a current {step} review")
        sources.append(readiness.review)
    if (error := task_plan_error(records, phase.subject)) is not None:
        raise WorkflowReviewError(error)
    fingerprint = step_input_fingerprint(
        "tasks", phase.record, sources, records, phase=phase.subject
    )
    return step_review_operation(
        phase.subject,
        phase.effort,
        "tasks",
        phase.record,
        sources,
        fingerprint,
        "explicit-delegation",
        f"Task plan authorized by deliver run {run['subject']} ({run['id']}).",
    )
