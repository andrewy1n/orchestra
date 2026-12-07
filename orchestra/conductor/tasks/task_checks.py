"""Run the task-close checks of a blueprint phase and record their results."""

from __future__ import annotations

from pathlib import Path

from orchestra.canon.project import Project
from orchestra.canon.project_config import load_project_config
from orchestra.conductor.verification.levels import run_trigger
from orchestra.conductor.verification.levels.quarantine import quarantined_from
from orchestra.conductor.verification.levels.records import RESULT_BY_STATUS, write_check_run
from orchestra.conductor.verification.levels.runner import PASS, SKIP
from orchestra.tuner.evidence.quarantine import QUARANTINE_TYPE

TASK_TRIGGER = "task-close"


def run_task_checks(
    project: Project, tree: Path, *, phase: str, effort: str, base: str, revision: str
) -> tuple[str, ...]:
    """Return one reason for each blocking task-close check that did not pass."""
    config = load_project_config(tree)
    quarantined = quarantined_from(tree, lambda: project.list(QUARANTINE_TYPE))
    run = run_trigger(tree, TASK_TRIGGER, revision, base=base, quarantined=quarantined)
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
    return tuple(
        f"task check {outcome.check_id}: {outcome.status}"
        for outcome in run.outcomes
        if outcome.gate == "block" and outcome.status not in (PASS, SKIP)
    )
