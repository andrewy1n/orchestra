from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from orchestra.canon.check_run import CheckRun, read_check_runs
from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.conductor.tasks import land_task, wave
from orchestra.conductor.verification.check import run_check
from orchestra.conductor.verification.requirements import requirement_status, verified_requirements
from orchestra.score.lookups import record_order
from orchestra.score.planning.acceptance import read_acceptance
from orchestra.score.planning.work_item import read_work_item
from orchestra.tools import Git, ToolError


@dataclass(frozen=True)
class VerificationRun:
    checks: tuple[land_task.CheckResult, ...]
    verified: frozenset[str]
    refusal: str = ""


def _manual_check(project: Project, acceptance: Record, revision: str) -> CheckRun | None:
    records = project.records()
    corrected = {
        record_id
        for record_id, values in project.derived(records).items()
        if values.get("corrected")
    }
    matches = [
        run
        for run in read_check_runs(records)
        if run.id not in corrected
        and run.criterion_id == acceptance["id"]
        and run.method == "manual"
        and run.revision == revision
    ]
    return max(matches, key=lambda run: record_order(run.record)) if matches else None


def _source_state(tree: Path) -> tuple[str, str]:
    head = Git(tree).head()
    status = Git(tree).run("status", "--porcelain", "--untracked-files=all")
    if status.returncode != 0:
        raise RuntimeError(f"git status failed: {status.stderr or status.stdout}")
    return head, status.stdout


def run_closing_checks(project: Project, landed: land_task.LandedTask) -> VerificationRun:
    item = land_task.work_item(project, landed.task)
    tree = Path(read_work_item(item).write_root or str(project.project_root))
    if not wave.is_closing_task(project.records(), landed.phase, item):
        return VerificationRun((), frozenset(), "work-item is not the phase closing task")
    try:
        before = _source_state(tree)
    except (RuntimeError, ToolError) as exc:
        return VerificationRun((), frozenset(), str(exc))
    if before[0] != landed.revision:
        return VerificationRun((), frozenset(), "source HEAD changed before closing verification")
    if before[1]:
        return VerificationRun((), frozenset(), "source state is dirty before closing verification")
    acceptances = sorted(
        land_task.acceptances_for(project, landed.task, landed.phase),
        key=lambda record: record["subject"],
    )
    if not acceptances:
        return VerificationRun((), frozenset(), "no active acceptance checks")
    checks: list[land_task.CheckResult] = []
    for acceptance in acceptances:
        if read_acceptance(acceptance).method == "manual":
            manual = _manual_check(project, acceptance, landed.revision)
            signed = manual is not None and bool(manual.signed_by)
            checks.append(
                land_task.CheckResult(
                    acceptance_id=acceptance["id"],
                    subject=acceptance["subject"],
                    check_run_id=manual.id if manual is not None and signed else "",
                    exit_code=(
                        0
                        if signed and manual is not None and manual.result == "pass"
                        else 1
                        if signed
                        else 3
                    ),
                    message="" if signed else "manual acceptance needs a human sign-off",
                )
            )
            continue
        outcome = run_check(
            acceptance_id=acceptance["id"],
            cwd=tree,
            project=project,
            execution_report=landed.report_id,
        )
        checks.append(
            land_task.CheckResult(
                acceptance_id=acceptance["id"],
                subject=acceptance["subject"],
                check_run_id=outcome.record["id"] if outcome.record else "",
                exit_code=outcome.exit_code,
                message=outcome.message,
            )
        )
        try:
            current = _source_state(tree)
        except (RuntimeError, ToolError) as exc:
            return VerificationRun(tuple(checks), frozenset(), str(exc))
        if current != before:
            return VerificationRun(
                tuple(checks),
                frozenset(),
                "source HEAD or working tree state changed during closing verification",
            )
    if landed.phase is None:
        return VerificationRun(tuple(checks), frozenset())
    statuses = requirement_status(project.records(), landed.phase, head=landed.revision)
    return VerificationRun(tuple(checks), verified_requirements(statuses))
