from __future__ import annotations

import sys
from pathlib import Path

from orchestra.canon.check_run import read_check_runs
from orchestra.canon.project import NewEvent, Project
from orchestra.canon.types import JsonObject
from orchestra.conductor.landing.github_pr import DirtyTreeError, require_clean_tree
from orchestra.conductor.verification.levels import CheckOutcome, TriggerRun, run_trigger
from orchestra.conductor.verification.levels.calibration import known_calibration
from orchestra.conductor.verification.levels.progress import watch_checks
from orchestra.conductor.verification.levels.quarantine import quarantined_from
from orchestra.conductor.verification.levels.runner import Reuse
from orchestra.config.project_config import load_project_config
from orchestra.tools import Git
from orchestra.tuner.evidence.check_signing import SignFailure, signing_key, try_sign_result
from orchestra.tuner.evidence.evidence_facts import CHECK_RUN_TYPE
from orchestra.tuner.evidence.levels import CheckKind, CheckResult, build_check_run_payload
from orchestra.tuner.evidence.quarantine import QUARANTINE_TYPE
from orchestra.tuner.evidence.record_facts import with_signature

LAND_TRIGGER = "land"
SIGNERS_PATH = ".tuner/allowed_signers"


def run_land_levels(
    project: Project, root: Path, phase: str, head: str, effort: str, *, base: str
) -> tuple[str, ...]:
    config = load_project_config(root)
    if any(level.trigger == LAND_TRIGGER and level.checks for level in config.levels.values()):
        try:
            require_clean_tree(root)
        except DirtyTreeError as error:
            print(error, file=sys.stderr)
            return ("clean work tree",)
    git = Git(root)
    signers = None if git.resolve(base) is None else git.show_bytes(base, SIGNERS_PATH)
    if signers is None:
        print(f"reuse disabled: no allowed_signers at {base}", file=sys.stderr)
    reuse = Reuse(
        lambda check_id: [
            run.record
            for run in read_check_runs(project.list(CHECK_RUN_TYPE))
            if run.check == check_id and run.record["subject"] == phase
        ],
        signers or b"",
        config.ci.python or None,
    )
    quarantined = quarantined_from(root, lambda: project.list(QUARANTINE_TYPE))
    kind, domain = known_calibration(project.records(), phase)
    run = run_trigger(
        root,
        LAND_TRIGGER,
        head,
        base=None,
        reuse=reuse,
        quarantined=quarantined,
        kind=kind,
        domain=domain,
        watch=watch_checks(root, phase, trigger=LAND_TRIGGER, scope=phase, revision=head),
    )
    key = signing_key()
    if key is None:
        print("signing disabled: no signing key", file=sys.stderr)
    kinds = {check_id: check.kind for check_id, check in config.checks.items()}
    results: list[NewEvent] = []
    for outcome in run.outcomes:
        payload: JsonObject = build_check_run_payload(
            subject=phase,
            check=outcome.check_id,
            kind=_kind(kinds[outcome.check_id]),
            trigger=LAND_TRIGGER,
            levels=outcome.levels,
            revision=head,
            result=_result(outcome),
            effort=effort,
            phase=phase,
            exit_code=outcome.exit_code,
            duration_s=outcome.duration_s,
            runner=outcome.runner,
            predicted_queue_s=outcome.predicted_queue_s,
            predicted_run_s=outcome.predicted_run_s,
            queue_s=outcome.queue_s if outcome.queue_s or outcome.runner is not None else None,
            run_s=outcome.run_s,
            timed_out=outcome.timed_out,
            execution_digest=outcome.execution_digest,
            scope_digest=outcome.scope_digest,
            reused_from=outcome.reused_from,
            new_findings=outcome.new_findings,
            new_fingerprints=outcome.new_fingerprints,
            stale_baseline=outcome.stale_baseline,
            attempts=outcome.attempts,
            flaky=outcome.flaky,
        )
        if key is not None and outcome.execution_digest and outcome.reused_from is None:
            signature = try_sign_result(payload, key)
            if isinstance(signature, SignFailure):
                print(
                    f"signing key {key} cannot sign check results: {signature.detail}",
                    file=sys.stderr,
                )
                return ("signing key",)
            payload = with_signature(payload, signature)
        results.append(NewEvent(phase, payload, outcome.output_tail))
    project.append(CHECK_RUN_TYPE, results)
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
