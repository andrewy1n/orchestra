"""Run the task-close checks of a blueprint phase and record their results."""

from __future__ import annotations

from pathlib import Path

from orchestra.canon.project import Project
from orchestra.canon.project_config import load_project_config
from orchestra.conductor.verification.levels import run_trigger
from orchestra.conductor.verification.levels.quarantine import quarantined_from
from orchestra.conductor.verification.levels.records import RESULT_BY_STATUS, write_check_run
from orchestra.conductor.verification.levels.runner import PASS, SKIP
from orchestra.conductor.verification.plan import resolve_verification_plan
from orchestra.score.planning.blueprint import current_blueprint
from orchestra.score.planning.phase import current_phase_model
from orchestra.score.planning.work_item import WorkItem
from orchestra.tools import Git
from orchestra.tuner.evidence.quarantine import QUARANTINE_TYPE

TASK_TRIGGER = "task-close"


def _task_changed_paths(tree: Path, base: str, revision: str) -> tuple[str, ...] | None:
    diff = Git(tree).run(
        "diff", "--name-only", "--diff-filter=d", "--no-renames", "-z", f"{base}...{revision}"
    )
    if diff.returncode != 0:
        return None
    return tuple(path for path in diff.stdout.split("\0") if path)


def run_task_checks(
    project: Project,
    tree: Path,
    *,
    phase: str,
    effort: str,
    base: str,
    revision: str,
    work_item: WorkItem | None = None,
) -> tuple[str, ...]:
    """Return one reason for each blocking task-close obligation that did not pass."""
    records = project.records()
    phase_model = current_phase_model(phase, records)
    blueprint = current_blueprint(records, phase)
    config = load_project_config(tree)
    quarantined = quarantined_from(tree, lambda: project.list(QUARANTINE_TYPE))
    diff_paths = _task_changed_paths(tree, base, revision)
    only_checks: set[str] | None = None
    if phase_model is not None and diff_paths is not None:
        plan_before = resolve_verification_plan(
            config=config,
            records=records,
            phase=phase_model,
            blueprint=blueprint,
            changed_paths=diff_paths,
            head=revision,
            base=base,
            scope="task",
            work_item=work_item,
            quarantined=quarantined,
        )
        only_checks = {
            ob.verifiers[0]
            for ob in plan_before.obligations
            if ob.source == "catalog" and ob.verifiers
        }

    run = run_trigger(
        tree,
        TASK_TRIGGER,
        revision,
        changed_paths=diff_paths,
        base=base,
        quarantined=quarantined,
        only_checks=only_checks,
    )
    for outcome in run.outcomes:
        write_check_run(
            project,
            phase=phase,
            effort=effort,
            check=config.checks[outcome.check_id],
            trigger=TASK_TRIGGER,
            levels=outcome.levels,
            revision=revision,
            result=RESULT_BY_STATUS.get(outcome.status, "insufficient"),
            exit_code=outcome.exit_code,
            duration_s=outcome.duration_s,
            timed_out=outcome.timed_out,
            body=outcome.output_tail,
            skip_reason=outcome.reason if outcome.status == SKIP else None,
        )

    reasons: list[str] = [
        f"task check {outcome.check_id}: {outcome.status}"
        for outcome in run.outcomes
        if outcome.gate == "block" and outcome.status not in (PASS, SKIP)
    ]
    failed_checks = {
        outcome.check_id
        for outcome in run.outcomes
        if outcome.gate == "block" and outcome.status not in (PASS, SKIP)
    }
    skipped_checks = {outcome.check_id for outcome in run.outcomes if outcome.status == SKIP}
    if phase_model is not None and diff_paths is not None:
        plan_after = resolve_verification_plan(
            config=config,
            records=project.records(),
            phase=phase_model,
            blueprint=blueprint,
            changed_paths=diff_paths,
            head=revision,
            base=base,
            scope="task",
            work_item=work_item,
            quarantined=quarantined,
        )
        for ob in plan_after.blocking:
            if ob.source == "catalog" and ob.status != "passed":
                check_id = ob.verifiers[0] if ob.verifiers else ""
                if check_id in failed_checks or check_id in skipped_checks:
                    continue
                reasons.append(f"task obligation {ob.id}: {ob.status}")
            elif ob.id.startswith("req:") and ob.status == "failed":
                reasons.append(f"task obligation {ob.id}: {ob.status}")
    return tuple(reasons)
