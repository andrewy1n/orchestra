from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from orchestra.canon.derive import attach_derived_all
from orchestra.canon.project import Project
from orchestra.canon.project_config import (
    CONFIG_PATH,
    ProjectConfig,
    ProjectConfigError,
    load_project_config,
    load_project_config_at_revision,
)
from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.verification.levels import CheckOutcome, run_trigger
from orchestra.conductor.verification.levels.records import RESULT_BY_STATUS, check_kind
from orchestra.conductor.verification.levels.runner import PASS, SKIP
from orchestra.score.workflow.workflow_reviews import Step, WorkflowReviewError
from orchestra.tools import Git
from orchestra.tuner.catalog import select_checks
from orchestra.tuner.evidence.levels import build_check_run_payload
from orchestra.tuner.evidence.quarantine import active_quarantines, utc_today

APPROVE_TRIGGERS: Mapping[Step, str] = {
    "spec": "spec-approve",
    "design": "design-approve",
    "tasks": "plan-approve",
}


@dataclass(frozen=True)
class ApproveGate:
    check_runs: tuple[JsonObject, ...] = ()
    blocking: tuple[str, ...] = ()
    advisory: tuple[str, ...] = ()
    overdue: tuple[str, ...] = ()

    @property
    def warnings(self) -> tuple[str, ...]:
        return (*(f"advisory check {failure}" for failure in self.advisory), *self.overdue)


def _committed_config(root: Path) -> ProjectConfig | None:
    git = Git(root)
    if not git.is_repository() or git.resolve("HEAD") is None:
        return None
    if not git.text("ls-tree", "--name-only", "HEAD", "--", CONFIG_PATH):
        return None
    return load_project_config_at_revision(root, "HEAD")


def _differs_from_head(root: Path, committed: ProjectConfig | None) -> bool:
    if committed is None:
        return True
    return Git(root).run("diff", "--quiet", "HEAD", "--", CONFIG_PATH).returncode != 0


def _gate_config(root: Path, trigger: str) -> ProjectConfig | None:
    path = root / CONFIG_PATH
    present = path.exists() or path.is_symlink()
    working = load_project_config(root) if present else None
    committed = _committed_config(root)
    if not any(c is not None and select_checks(c, trigger) for c in (working, committed)):
        return None
    if working is None:
        raise ProjectConfigError(f"{CONFIG_PATH} is missing but HEAD declares {trigger} checks")
    if _differs_from_head(root, committed):
        raise ProjectConfigError(f"{CONFIG_PATH} differs from HEAD; commit it before the review")
    return working


def _describe(outcome: CheckOutcome) -> str:
    detail = f": {outcome.reason}" if outcome.reason else ""
    return f"{outcome.check_id} ({outcome.status}{detail})"


def run_approve_gate(
    project: Project, records: list[Record], *, phase: str, effort: str, step: Step
) -> ApproveGate:
    trigger = APPROVE_TRIGGERS.get(step)
    if trigger is None:
        return ApproveGate()
    root = project.project_root
    try:
        config = _gate_config(root, trigger)
        if config is None:
            return ApproveGate()
        revision = Git(root).head()
        run = run_trigger(
            root,
            trigger,
            revision,
            base=None,
            phase=phase,
            records=attach_derived_all(records, project.derived(records)),
            quarantined=active_quarantines(records, utc_today(), root),
        )
    except (OSError, RuntimeError, ValueError) as error:
        raise WorkflowReviewError(f"{trigger} checks cannot run: {error}") from error
    failed = [o for o in run.outcomes if o.status not in (PASS, SKIP)]
    return ApproveGate(
        check_runs=_check_runs(config, run.outcomes, phase, effort, trigger, revision),
        blocking=tuple(_describe(o) for o in failed if o.gate == "block"),
        advisory=tuple(_describe(o) for o in failed if o.gate != "block"),
        overdue=tuple(
            f"level {level.name} ran longer than its {level.budget_s}s budget"
            for level in run.levels
            if level.over_budget
        ),
    )


def _check_runs(
    config: ProjectConfig,
    outcomes: Sequence[CheckOutcome],
    phase: str,
    effort: str,
    trigger: str,
    revision: str,
) -> tuple[JsonObject, ...]:
    return tuple(
        {
            "op": "create",
            "type": "tuner:check-run",
            "subject": phase,
            "payload": build_check_run_payload(
                subject=phase,
                check=o.check_id,
                kind=check_kind(config.checks[o.check_id]),
                trigger=trigger,
                levels=o.levels,
                revision=revision,
                result=RESULT_BY_STATUS[o.status],
                effort=effort,
                exit_code=o.exit_code,
                duration_s=o.duration_s,
                timed_out=o.timed_out,
                skip_reason=o.reason if o.status == SKIP else None,
                new_findings=o.new_findings,
                new_fingerprints=o.new_fingerprints,
                stale_baseline=o.stale_baseline,
                attempts=o.attempts,
                flaky=o.flaky,
            ),
            "body": o.output_tail,
        }
        for o in outcomes
        if o.status in RESULT_BY_STATUS
    )
