from __future__ import annotations

import sys
from pathlib import Path

from orchestra.canon.project import Project
from orchestra.canon.project_config import load_project_config
from orchestra.conductor.verification.levels import CheckOutcome, TriggerRun, run_trigger
from orchestra.tuner.evidence.evidence_facts import CHECK_RUN_TYPE
from orchestra.tuner.evidence.levels import CheckKind, CheckResult, build_check_run_payload

LAND_TRIGGER = "land"


def run_land_levels(
    project: Project, root: Path, phase: str, head: str, effort: str
) -> tuple[str, ...]:
    run = run_trigger(root, LAND_TRIGGER, head)
    kinds = {check_id: check.kind for check_id, check in load_project_config(root).checks.items()}
    for outcome in run.outcomes:
        project.create(
            record_type=CHECK_RUN_TYPE,
            subject=phase,
            payload=build_check_run_payload(
                subject=phase,
                check=outcome.check_id,
                kind=_kind(kinds[outcome.check_id]),
                trigger=LAND_TRIGGER,
                levels=outcome.levels,
                revision=head,
                result=_result(outcome),
                effort=effort,
                exit_code=outcome.exit_code,
                duration_s=outcome.duration_s,
                timed_out=outcome.timed_out,
            ),
        )
    _report(run)
    return tuple(o.check_id for o in run.outcomes if _is_blocking_failure(o))


def _kind(kind: str) -> CheckKind:
    if kind == "static" or kind == "dynamic" or kind == "review" or kind == "human":
        return kind
    raise ValueError(f"unknown check kind {kind!r}")


def _result(outcome: CheckOutcome) -> CheckResult:
    if outcome.status == "pass":
        return "pass"
    return "insufficient" if outcome.status == "awaiting-input" else "fail"


def _is_blocking_failure(outcome: CheckOutcome) -> bool:
    return outcome.gate == "block" and outcome.status != "pass"


def _report(run: TriggerRun) -> None:
    for outcome in run.outcomes:
        if outcome.status == "pass":
            continue
        label = "blocking" if outcome.gate == "block" else "advisory"
        print(f"land check {outcome.check_id} ({label}): {outcome.status}", file=sys.stderr)
