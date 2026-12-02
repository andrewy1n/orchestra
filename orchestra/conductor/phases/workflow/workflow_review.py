from __future__ import annotations

from collections.abc import Sequence

from orchestra.canon.payload_view import payload_field_equals
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, Record
from orchestra.score.lookups import current_phase, record_order
from orchestra.score.planning.analyze import analyze_phase, task_plan_error
from orchestra.score.planning.effort import current_effort
from orchestra.score.planning.phase import Phase
from orchestra.score.workflow.workflow_reviews import (
    REVIEW_AUTHORITIES,
    Authority,
    Step,
    WorkflowReviewError,
    artifact_for_step,
    deliver_run_for_task_plan,
    has_blocking_behavior_question,
    step_input_fingerprint,
    step_readiness,
)


def _latest_review(records: Sequence[Record], phase: str, step: Step) -> Record | None:
    reviews = [
        record
        for record in records
        if record["record_type"] == "score:step-review"
        and record["payload"].get("phase") == phase
        and record["payload"].get("step") == step
    ]
    return max(reviews, key=record_order) if reviews else None


def _required_source_reviews(records: Sequence[Record], phase: str, step: Step) -> list[Record]:
    dependencies: tuple[Step, ...]
    if step == "design":
        dependencies = ("spec",)
    elif step == "tasks":
        dependencies = ("spec", "design")
    else:
        dependencies = ()
    reviews = [_latest_review(records, phase, dependency) for dependency in dependencies]
    if any(review is None for review in reviews):
        raise WorkflowReviewError(f"{step} review requires current upstream reviews")
    return [review for review in reviews if review is not None]


def _analysis_errors(records: Sequence[Record], phase: str, step: Step) -> list[str]:
    if step not in ("spec", "design"):
        return []
    report = analyze_phase(records, phase, stage=step)
    return [finding.message for finding in report.findings if finding.severity == "error"]


def _review_operation(
    phase: str,
    effort: str,
    step: Step,
    artifact: Record,
    sources: Sequence[Record],
    fingerprint: str,
    authority: Authority,
    basis: str,
) -> JsonObject:
    return {
        "op": "create",
        "type": "score:step-review",
        "subject": f"{phase}-{step}-{fingerprint[:16]}",
        "payload": {
            "effort": effort,
            "phase": phase,
            "step": step,
            "reviewed_artifact": artifact["id"],
            "reviewed_revision": artifact["revision"],
            "input_fingerprint": fingerprint,
            "source_reviews": [record["id"] for record in sources],
            "authority": authority,
            "basis": basis,
        },
    }


def deliver_task_plan_review(records: list[Record], phase: Phase) -> JsonObject | None:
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
    fingerprint = step_input_fingerprint("tasks", phase.record, sources, records)
    return _review_operation(
        phase.subject,
        phase.effort,
        "tasks",
        phase.record,
        sources,
        fingerprint,
        "explicit-delegation",
        f"Task plan authorized by deliver run {run['subject']} ({run['id']}).",
    )


def record_step_review(
    project: Project,
    *,
    phase: str,
    step: Step,
    artifact: Record,
    authority: str | None,
    basis: str | None,
    source_reviews: Sequence[Record] = (),
) -> Record:
    if (
        authority is not None
        and authority != "user-approval"
        and authority != "explicit-delegation"
    ):
        raise WorkflowReviewError(f"unsupported review authority {authority!r}")
    token = project.change_token()
    records = project.records()
    phase_record = current_phase(phase, records)
    if phase_record is None:
        raise WorkflowReviewError(f"unknown phase {phase!r}")
    if step == "spec" and has_blocking_behavior_question(records, phase):
        raise WorkflowReviewError("blocking behavior question prevents specification readiness")
    current_artifact = next((record for record in records if record["id"] == artifact["id"]), None)
    if current_artifact is None or current_artifact["revision"] != artifact["revision"]:
        raise WorkflowReviewError("reviewed artifact changed before review")
    if step == "design":
        expected = artifact_for_step(records, phase, step)
        if expected is None or expected["id"] != current_artifact["id"]:
            raise WorkflowReviewError(f"reviewed artifact must be the current design for {phase!r}")
    required_sources = _required_source_reviews(records, phase, step)
    sources = list(source_reviews) if source_reviews else required_sources
    if [record["id"] for record in sources] != [record["id"] for record in required_sources]:
        raise WorkflowReviewError("review sources are not current")
    if step in ("spec", "design"):
        errors = _analysis_errors(records, phase, step)
        if errors:
            raise WorkflowReviewError("; ".join(errors))
    fingerprint = step_input_fingerprint(step, current_artifact, sources, records)
    existing = _latest_review(records, phase, step)
    if existing is not None and (
        any(payload_field_equals(existing, "authority", value) for value in REVIEW_AUTHORITIES)
        and existing["payload"].get("reviewed_artifact") == current_artifact["id"]
        and existing["payload"].get("input_fingerprint") == fingerprint
        and existing["payload"].get("source_reviews") == [record["id"] for record in sources]
    ):
        return existing
    if authority is None or not basis:
        raise WorkflowReviewError("a new review requires an authority and basis")
    effort = phase_record["payload"].get("effort")
    if not isinstance(effort, str):
        raise WorkflowReviewError("phase has no effort")
    subject = f"{phase}-{step}-{fingerprint[:16]}"
    project.apply_at_snapshot(
        [
            _review_operation(
                phase, effort, step, current_artifact, sources, fingerprint, authority, basis
            )
        ],
        token,
    )
    return project.resolve("score:step-review", subject)
