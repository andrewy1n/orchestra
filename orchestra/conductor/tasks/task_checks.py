"""Run the task-close checks of a blueprint phase and record their results."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from orchestra.canon.check_run import CHECK_RUN_TYPE
from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.conductor.verification.levels import run_trigger
from orchestra.conductor.verification.levels.cache_lookup import phase_cache_lookup
from orchestra.conductor.verification.levels.calibration import known_calibration
from orchestra.conductor.verification.levels.progress import watch_checks
from orchestra.conductor.verification.levels.quarantine import quarantined_from
from orchestra.conductor.verification.levels.records import (
    RESULT_BY_STATUS,
    new_check_run,
    write_check_runs,
)
from orchestra.conductor.verification.levels.runner import (
    PASS,
    SKIP,
    CheckOutcome,
    Unavailable,
    git_paths,
)
from orchestra.conductor.verification.plan import VerificationPlan, resolve_verification_plan
from orchestra.config.project_config import load_project_config
from orchestra.score.planning.blueprint import current_blueprint
from orchestra.score.planning.phase import current_phase_model
from orchestra.score.planning.work_item import WorkItem
from orchestra.tuner.evidence.levels import FailureOwner
from orchestra.tuner.evidence.quarantine import QUARANTINE_TYPE

TASK_TRIGGER = "task-close"
OUTSIDE_THE_DIFF = "outside-the-diff"


@dataclass(frozen=True)
class TaskCheckRefusal:
    reason: str
    owner: FailureOwner = "code"


def run_task_checks(
    project: Project,
    tree: Path,
    *,
    phase: str,
    effort: str,
    base: str,
    revision: str,
    work_item: WorkItem,
) -> tuple[str, ...]:
    return tuple(
        refusal.reason
        for refusal in task_check_refusals(
            project,
            tree,
            phase=phase,
            effort=effort,
            base=base,
            revision=revision,
            work_item=work_item,
        )
    )


def task_check_refusals(
    project: Project,
    tree: Path,
    *,
    phase: str,
    effort: str,
    base: str,
    revision: str,
    work_item: WorkItem,
) -> tuple[TaskCheckRefusal, ...]:
    """Return one refusal for each blocking task-close obligation that did not pass."""
    records = project.records()
    phase_model = current_phase_model(phase, records)
    if phase_model is None:
        return (TaskCheckRefusal(f"task checks: phase {phase!r} not found"),)
    diff_paths = git_paths(tree, f"{base}...{revision}")
    if isinstance(diff_paths, Unavailable):
        return (TaskCheckRefusal(f"task checks: changed paths unavailable: {diff_paths.reason}"),)
    blueprint = current_blueprint(records, phase)
    config = load_project_config(tree)
    quarantined = quarantined_from(tree, lambda: project.list(QUARANTINE_TYPE))

    def plan(snapshot: Sequence[Record]) -> VerificationPlan:
        return resolve_verification_plan(
            config=config,
            records=snapshot,
            phase=phase_model,
            blueprint=blueprint,
            changed_paths=diff_paths,
            head=revision,
            base=base,
            scope="task",
            work_item=work_item,
            quarantined=quarantined,
        )

    kind, domain = known_calibration(records, phase)
    run = run_trigger(
        tree,
        TASK_TRIGGER,
        revision,
        changed_paths=diff_paths,
        base=base,
        quarantined=quarantined,
        kind=kind,
        domain=domain,
        phase=phase,
        cache_lookup=phase_cache_lookup(lambda: project.list(CHECK_RUN_TYPE), phase, TASK_TRIGGER),
        only_checks={
            ob.verifiers[0]
            for ob in plan(records).obligations
            if ob.source == "catalog" and ob.verifiers
        },
        watch=watch_checks(
            tree, phase, trigger=TASK_TRIGGER, scope=work_item.subject, revision=revision
        ),
    )
    results = [
        new_check_run(
            phase=phase,
            effort=effort,
            check=config.checks[outcome.check_id],
            trigger=TASK_TRIGGER,
            levels=outcome.levels,
            revision=revision,
            result=RESULT_BY_STATUS.get(outcome.status, "insufficient"),
            exit_code=outcome.exit_code,
            duration_s=outcome.duration_s,
            runner=outcome.runner,
            predicted_queue_s=outcome.predicted_queue_s,
            predicted_run_s=outcome.predicted_run_s,
            queue_s=outcome.queue_s if outcome.queue_s or outcome.runner is not None else None,
            run_s=outcome.run_s,
            timed_out=outcome.timed_out,
            body=outcome.output_tail,
            skip_reason=outcome.reason if outcome.status == SKIP else None,
            execution_digest=outcome.execution_digest,
            scope_digest=outcome.scope_digest,
            reused_from=outcome.reused_from,
            attempts=outcome.attempts,
            flaky=outcome.flaky,
            owner=outcome.owner,
            refreshed=outcome.refreshed,
            failing_node_ids=outcome.failing_node_ids,
            replay_revision=outcome.replay_revision,
        )
        for outcome in run.outcomes
    ]
    write_check_runs(project, results)

    failed_checks = {
        outcome.check_id: outcome
        for outcome in run.outcomes
        if outcome.gate == "block" and outcome.status not in (PASS, SKIP)
    }
    refusals = [
        TaskCheckRefusal(_check_refusal(outcome), outcome.owner or "code")
        for outcome in failed_checks.values()
    ]
    reported = failed_checks.keys() | {o.check_id for o in run.outcomes if o.status == SKIP}
    for ob in plan(project.records()).blocking:
        if (
            ob.source == "catalog" and ob.status != "passed" and ob.verifiers[0] not in reported
        ) or (ob.source == "blueprint" and ob.status == "failed"):
            refusals.append(TaskCheckRefusal(f"task obligation {ob.id}: {ob.status}"))
    return tuple(refusals)


def _check_refusal(outcome: CheckOutcome) -> str:
    reason = f"task check {outcome.check_id}: {outcome.status}"
    if outcome.owner == OUTSIDE_THE_DIFF:
        named = ", ".join(outcome.failing_node_ids) or "unrecorded nodes"
        revision = outcome.replay_revision or "unrecorded"
        reason = f"{reason}: {OUTSIDE_THE_DIFF} {named} at merge-base {revision}"
    if outcome.reason:
        return f"{reason}: {outcome.reason}"
    return reason
