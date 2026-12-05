"""Build the NDJSON `apply` batch that closes a work-item.

Reads a close-request JSON describing the work-item's active acceptances,
each criterion's evidence, and the transition to apply.

For `method` `tdd` or `check`, the binary check-run must already exist
(from `orchestra check`). The request references that runner-produced
`check_run_id` and copies its `result` for the refusal gate — this
script does not invent pass/fail or emit a `tuner:check-run` create
for those methods.

On a `done` transition, each referenced check-run is loaded from the
artifact store (same discovery as `orchestra check`: store from `--store` or the
location bound to the process cwd, `--cwd` for git ancestry only) and matched on criterion_id, runner,
result, and revision when the request carries them. Fabricated ids or
field mismatches refuse the batch.

For `method` `tdd` on a `done` transition, the request must also carry
red-first evidence (`red_check_run_id` and copied fail fields). The red
check-run is resolved from the store the same way; ancestry uses the
store's revisions (or a dirty red with `diff_sha256`), with a non-empty diff digest.

For `method` `manual`, the request carries `result` / `revision` /
`signed_by` and this script emits one `tuner:check-run` create per
entry (linked `informed_by` both its acceptance and the
execution-report when there is one).

An optional `tuner:finding` and the work-item transition follow, in
that order -- ready to feed straight into `canon apply`.

What it enforces: closing to `done` while a criterion is unmet or was
never checked requires a `finding` in the same request, or the batch
is refused outright rather than silently written without one. Pass-only
`tdd` closes without red evidence are refused the same way.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TypedDict, TypeGuard, get_args

from orchestra.canon.errors import RecordShapeError
from orchestra.canon.project import Project
from orchestra.canon.project_config import CONFIG_PATH, ProjectConfigError, load_project_config
from orchestra.canon.types import JsonObject, JsonValue
from orchestra.canon.workspace import Workspace
from orchestra.conductor.landing.landing import landing_base
from orchestra.conductor.tasks.close.task_close import (
    RUNNER_METHODS,
    CloseRefusal,
    CloseRefused,
    CriterionRequest,
    criterion_problem,
    decide_close,
)
from orchestra.conductor.verification.levels import run_trigger
from orchestra.conductor.verification.levels.quarantine import quarantined_from
from orchestra.conductor.verification.levels.runner import AWAITING_INPUT, PASS, SKIP
from orchestra.score.planning.work_item import read_work_item
from orchestra.tools import ToolError
from orchestra.tools.git import Git
from orchestra.tuner.catalog import select_checks
from orchestra.tuner.evidence.levels import CheckKind, CheckResult, build_check_run_payload
from orchestra.tuner.evidence.quarantine import QUARANTINE_TYPE

TASK_CLOSE_TRIGGER = "task-close"


class FindingRequest(TypedDict):
    claim: str
    basis: str
    invalidated_when: str
    body: str
    phase: str | None


class CloseRequest(TypedDict):
    subject: str
    effort: str
    work_item_id: str
    transition: str
    acceptance_ids: list[str]
    criteria: list[CriterionRequest]
    execution_report_id: str | None
    finding: FindingRequest | None


class CloseRequestError(Exception):
    """Malformed close-request -- exit 1, distinct from a policy refusal."""


def _is_object_mapping(value: object) -> TypeGuard[Mapping[str, object]]:
    return isinstance(value, Mapping)


def _is_object_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _parse_close_request(raw: Mapping[str, object]) -> CloseRequest:
    required = ("subject", "effort", "work_item_id", "transition")
    fields: dict[str, str] = {}
    for key in required:
        value = raw.get(key)
        if not isinstance(value, str):
            raise CloseRequestError(f"missing field: '{key}'")
        fields[key] = value

    acceptance_ids = raw.get("acceptance_ids")
    if not _is_object_list(acceptance_ids) or not all(
        isinstance(value, str) for value in acceptance_ids
    ):
        raise CloseRequestError("missing field: 'acceptance_ids'")
    parsed_acceptance_ids: list[str] = [value for value in acceptance_ids if isinstance(value, str)]

    raw_criteria = raw.get("criteria", [])
    if not _is_object_list(raw_criteria):
        raise CloseRequestError("field 'criteria' must be a list")
    criteria: list[CriterionRequest] = []
    criterion_fields = (
        "criterion_id",
        "method",
        "result",
        "revision",
        "signed_by",
        "check_run_id",
        "red_check_run_id",
        "red_result",
        "red_runner",
        "red_revision",
        "red_diff_sha256",
        "red_body",
        "red_failing_node_ids",
        "runner",
    )
    for raw_entry in raw_criteria:
        if not _is_object_mapping(raw_entry):
            raise CloseRequestError("each criteria entry must be an object")
        if "_provided_fields" in raw_entry:
            raise CloseRequestError("field '_provided_fields' is reserved")
        criterion_values: dict[str, str] = {}
        for key in criterion_fields:
            value = raw_entry.get(key)
            if key in raw_entry and not isinstance(value, str):
                raise CloseRequestError(f"criterion field '{key}' must be a string")
            criterion_values[key] = value if isinstance(value, str) else ""
        entry: CriterionRequest = {
            "criterion_id": criterion_values["criterion_id"],
            "method": criterion_values["method"] if "method" in raw_entry else None,
            "result": criterion_values["result"],
            "revision": criterion_values["revision"],
            "signed_by": criterion_values["signed_by"],
            "check_run_id": criterion_values["check_run_id"],
            "red_check_run_id": criterion_values["red_check_run_id"],
            "red_result": criterion_values["red_result"],
            "red_runner": criterion_values["red_runner"],
            "red_revision": criterion_values["red_revision"],
            "red_diff_sha256": criterion_values["red_diff_sha256"],
            "red_body": criterion_values["red_body"],
            "red_failing_node_ids": criterion_values["red_failing_node_ids"],
            "runner": criterion_values["runner"],
            "_provided_fields": [key for key in criterion_fields if key in raw_entry],
        }
        criteria.append(entry)

    execution_report_id = raw.get("execution_report_id")
    if execution_report_id is not None and not isinstance(execution_report_id, str):
        raise CloseRequestError("field 'execution_report_id' must be a string")
    raw_finding = raw.get("finding")
    finding: FindingRequest | None = None
    if raw_finding is not None:
        if not _is_object_mapping(raw_finding):
            raise CloseRequestError("field 'finding' must be an object")
        finding_fields = ("claim", "basis", "invalidated_when", "body", "phase")
        values: dict[str, str] = {}
        for key in finding_fields:
            value = raw_finding.get(key)
            if key == "phase" and value is None:
                values[key] = ""
                continue
            if not isinstance(value, str):
                raise CloseRequestError(f"finding missing field: '{key}'")
            values[key] = value
        finding = {
            "claim": values["claim"],
            "basis": values["basis"],
            "invalidated_when": values["invalidated_when"],
            "body": values["body"],
            "phase": values["phase"] or None,
        }

    return {
        "subject": fields["subject"],
        "effort": fields["effort"],
        "work_item_id": fields["work_item_id"],
        "transition": fields["transition"],
        "acceptance_ids": parsed_acceptance_ids,
        "criteria": criteria,
        "execution_report_id": execution_report_id,
        "finding": finding,
    }


def _check_kind(kind: str) -> CheckKind:
    for known in get_args(CheckKind):
        if kind == known:
            return known
    raise CloseRefused(f"unknown check kind: {kind}")


def _level_check_ops(project: Project, subject: str, effort: str, cwd: Path) -> list[JsonObject]:
    if not (cwd / CONFIG_PATH).is_file():
        return []
    try:
        config = load_project_config(cwd)
        selected = select_checks(config, TASK_CLOSE_TRIGGER)
    except ProjectConfigError as exc:
        raise CloseRefused(f"task-close checks cannot be selected: {exc}") from exc
    if not selected:
        return []
    try:
        revision = Git(cwd).head()
    except ToolError as exc:
        raise CloseRefused(f"task-close checks need a git revision: {exc}") from exc
    item = project.find("score:work-item", subject)
    try:
        if item is None:
            raise ValueError(f"work-item {subject!r} not found")
        phase = read_work_item(item).phase
        if phase is None:
            raise ValueError(f"work-item {subject!r} has no phase")
        base = landing_base(project, phase)
    except (RecordShapeError, ValueError) as exc:
        raise CloseRefused(f"task-close checks need a Landing base: {exc}") from exc
    quarantined = quarantined_from(cwd, lambda: project.list(QUARANTINE_TYPE))
    run = run_trigger(cwd, TASK_CLOSE_TRIGGER, revision, base=base, quarantined=quarantined)
    kinds = {s.check.id: s.check.kind for s in selected}
    ops: list[JsonObject] = []
    for outcome in run.outcomes:
        result: CheckResult = "pass" if outcome.status == PASS else "fail"
        if outcome.status == AWAITING_INPUT:
            result = "insufficient"
        if outcome.status == SKIP:
            result = "skip"
        ops.append(
            JsonObject(
                {
                    "op": "create",
                    "type": "tuner:check-run",
                    "subject": subject,
                    "payload": build_check_run_payload(
                        subject=subject,
                        check=outcome.check_id,
                        kind=_check_kind(kinds[outcome.check_id]),
                        trigger=TASK_CLOSE_TRIGGER,
                        levels=outcome.levels,
                        revision=revision,
                        result=result,
                        effort=effort,
                        exit_code=outcome.exit_code,
                        duration_s=outcome.duration_s,
                        timed_out=outcome.timed_out,
                        skip_reason=outcome.reason if outcome.status == SKIP else None,
                        new_findings=outcome.new_findings,
                        new_fingerprints=outcome.new_fingerprints,
                        stale_baseline=outcome.stale_baseline,
                        attempts=outcome.attempts,
                        flaky=outcome.flaky,
                    ),
                }
            )
        )
    if run.blocked:
        names = ", ".join(
            o.check_id for o in run.outcomes if o.gate == "block" and o.status not in (PASS, SKIP)
        )
        raise CloseRefused(f"blocking task-close check failed: {names}", check_run_ops=ops)
    return ops


def build_batch(
    request: Mapping[str, object],
    project: Project,
    *,
    cwd: str | Path | None = None,
) -> list[JsonObject]:
    parsed_request = _parse_close_request(request)
    try:
        subject = parsed_request["subject"]
        effort = parsed_request["effort"]
        work_item_id = parsed_request["work_item_id"]
        transition = parsed_request["transition"]
        acceptance_ids = list(parsed_request["acceptance_ids"])
        criteria = list(parsed_request.get("criteria", []))
    except KeyError as exc:
        raise CloseRequestError(f"missing field: {exc}") from exc

    execution_report_id = parsed_request.get("execution_report_id")
    finding = parsed_request.get("finding")
    work_cwd = Path(cwd) if cwd is not None else Path.cwd()

    problem = criterion_problem(criteria, acceptance_ids)
    if problem:
        raise CloseRequestError(problem)

    decision = decide_close(
        project,
        criteria,
        acceptance_ids=acceptance_ids,
        cwd=work_cwd,
        transition=transition,
        has_finding=bool(finding),
    )
    if isinstance(decision, CloseRefusal):
        raise CloseRefused(decision.reason)

    ops: list[JsonObject] = []
    if transition == "done":
        ops.extend(_level_check_ops(project, subject, effort, work_cwd))
    for entry in criteria:
        method = entry["method"]
        if method in RUNNER_METHODS:
            # Runner already wrote the check-run; do not invent another.
            continue
        payload: JsonObject = {
            "criterion_id": entry["criterion_id"],
            "revision": entry["revision"],
            "result": entry["result"],
            "effort": effort,
            "method": method,
            "signed_by": entry.get("signed_by", ""),
        }
        informed_by: list[JsonValue] = [entry["criterion_id"]]
        if execution_report_id:
            informed_by.append(execution_report_id)
        payload["informed_by"] = informed_by
        ops.append(
            JsonObject(
                {
                    "op": "create",
                    "type": "tuner:check-run",
                    "subject": subject,
                    "payload": payload,
                }
            )
        )

    if finding:
        try:
            phase: object = finding.get("phase")
            if phase is None:
                work_item = project.get(work_item_id, "score:work-item")
                try:
                    phase = read_work_item(work_item).phase
                except RecordShapeError as exc:
                    raise CloseRequestError(str(exc)) from exc
            if not isinstance(phase, str):
                raise CloseRequestError(f"work-item {work_item_id!r} has no phase")
            finding_payload: JsonObject = {
                "claim": finding["claim"],
                "basis": finding["basis"],
                "invalidated_when": finding["invalidated_when"],
                "effort": effort,
                "phase": phase,
                # Hardcoded, not passed through: this finding exists to
                # surface a deferred/unmet criterion under handoff's Needs
                # Human role, which only fires on needs="human".
                "needs": "human",
            }
            finding_body = finding["body"]
        except KeyError as exc:
            raise CloseRequestError(f"finding missing field: {exc}") from exc
        ops.append(
            JsonObject(
                {
                    "op": "create",
                    "type": "tuner:finding",
                    "subject": subject,
                    "payload": finding_payload,
                    "body": finding_body,
                }
            )
        )

    ops.append(
        JsonObject(
            {
                "op": "update",
                "type": "score:work-item",
                "id": work_item_id,
                "transition": transition,
                "expected_revision": "@current",
            }
        )
    )
    return ops


def _read(path: str) -> str:
    if path == "-":
        return sys.stdin.read()
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _write(path: str, text: str) -> None:
    if path == "-":
        sys.stdout.write(text)
        return
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def main(argv: list[str] | None, *, workspace: Callable[[], Workspace]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input", default="-", help="close-request JSON path, or '-' for stdin (default)"
    )
    parser.add_argument(
        "--out", default="-", help="NDJSON output path, or '-' for stdout (default)"
    )
    parser.add_argument(
        "--cwd",
        default=None,
        help="git cwd for red-first ancestry checks (default: process cwd)",
    )
    args = parser.parse_args(argv)

    try:
        request = json.loads(_read(args.input))
    except json.JSONDecodeError as exc:
        print(f"close-request is not valid JSON: {exc}", file=sys.stderr)
        return 1

    project = workspace().open()

    try:
        ops = build_batch(request, project, cwd=args.cwd)
    except CloseRefused as exc:
        if exc.check_run_ops:
            _write(args.out, "\n".join(json.dumps(op) for op in exc.check_run_ops) + "\n")
        print(f"close refused: {exc}", file=sys.stderr)
        return 2
    except CloseRequestError as exc:
        print(f"close-request malformed: {exc}", file=sys.stderr)
        return 1

    _write(args.out, "\n".join(json.dumps(op) for op in ops) + "\n")
    return 0
