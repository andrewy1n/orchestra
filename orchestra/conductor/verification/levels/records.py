from __future__ import annotations

from collections.abc import Mapping, Sequence

from orchestra.canon.check_run import CHECK_RUN_TYPE
from orchestra.canon.project import NewEvent, Project, Record
from orchestra.conductor.verification.levels.runner import FAIL, PASS, SKIP, TIMEOUT
from orchestra.config.project_config import CheckSpec
from orchestra.tuner.evidence.levels import (
    CheckKind,
    CheckResult,
    FailureOwner,
    build_check_run_payload,
)

RESULT_BY_STATUS: Mapping[str, CheckResult] = {
    PASS: "pass",
    FAIL: "fail",
    TIMEOUT: "fail",
    SKIP: "skip",
}


def check_kind(check: CheckSpec) -> CheckKind:
    if check.kind in ("static", "dynamic", "review", "human"):
        return check.kind
    raise ValueError(f"unknown check kind: {check.kind}")


def write_check_runs(project: Project, runs: Sequence[NewEvent]) -> list[Record]:
    return project.append(CHECK_RUN_TYPE, runs)


def new_check_run(
    *,
    phase: str,
    effort: str,
    check: CheckSpec,
    trigger: str,
    levels: tuple[str, ...],
    revision: str,
    result: CheckResult,
    exit_code: int | None = None,
    duration_s: float | None = None,
    runner: str | None = None,
    predicted_queue_s: float | None = None,
    predicted_run_s: float | None = None,
    queue_s: float | None = None,
    run_s: float | None = None,
    timed_out: bool = False,
    body: str = "",
    skip_reason: str | None = None,
    execution_digest: str | None = None,
    scope_digest: str | None = None,
    reused_from: str | None = None,
    new_findings: int | None = None,
    new_fingerprints: Sequence[str] = (),
    stale_baseline: Sequence[str] = (),
    attempts: int | None = None,
    flaky: bool = False,
    owner: FailureOwner | None = None,
    refreshed: bool = False,
    failing_node_ids: Sequence[str] = (),
    replay_revision: str | None = None,
) -> NewEvent:
    payload = build_check_run_payload(
        subject=phase,
        check=check.id,
        kind=check_kind(check),
        trigger=trigger,
        levels=levels,
        revision=revision,
        result=result,
        effort=effort,
        phase=phase,
        exit_code=exit_code,
        duration_s=duration_s,
        runner=runner,
        predicted_queue_s=predicted_queue_s,
        predicted_run_s=predicted_run_s,
        queue_s=queue_s,
        run_s=run_s,
        timed_out=timed_out,
        skip_reason=skip_reason,
        execution_digest=execution_digest,
        scope_digest=scope_digest,
        reused_from=reused_from,
        new_findings=new_findings,
        new_fingerprints=new_fingerprints,
        stale_baseline=stale_baseline,
        attempts=attempts,
        flaky=flaky,
        owner=owner,
        refreshed=refreshed,
        failing_node_ids=failing_node_ids,
        replay_revision=replay_revision,
    )
    return NewEvent(phase, payload, body)
