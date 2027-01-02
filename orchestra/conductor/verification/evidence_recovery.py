"""Inventory legacy close evidence and recover attributable records for unfinished work."""

from __future__ import annotations

import re
from typing import TypedDict

from orchestra.canon.check_run import CHECK_RUN_TYPE, read_check_runs
from orchestra.canon.index import RecordIndex
from orchestra.canon.lifecycle import is_inactive, is_superseded
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.verification.check import RUNNER
from orchestra.score.lookups import (
    corrected_ids,
    current_phase,
    owning_work_item,
    readable_acceptances,
    record_order,
)
from orchestra.score.planning.acceptance import read_acceptance
from orchestra.score.planning.oracle_policy import parse_freeze
from orchestra.score.planning.work_item import read_work_item
from orchestra.tuner.plugins.manifest import ManifestError, resolve_commit


class RecoveryReport(TypedDict):
    applied: bool
    recoverable: list[str]
    fresh_proof_required: list[str]
    historical: list[str]


def _finished(state: str) -> bool:
    return state == "done" or is_inactive(state)


def _valid_freeze(payload: JsonObject) -> bool:
    try:
        parse_freeze(payload)
    # nosemgrep: orchestra.fail-loud-except -- a predicate: an invalid freeze is not used
    except ValueError:
        return False
    return True


def _phase_of(records: list[Record], slug: object) -> Record | None:
    return current_phase(slug, records) if isinstance(slug, str) else None


def recover_evidence(project: Project, *, apply: bool = False) -> RecoveryReport:
    token = project.change_token()
    records = project.records()
    index = RecordIndex(records)
    report: RecoveryReport = {
        "applied": False,
        "recoverable": [],
        "fresh_proof_required": [],
        "historical": [],
    }
    ops: list[JsonObject] = []
    tasks = index.of_type("score:work-item")
    corrected = corrected_ids(records, snapshot=False)
    runs = [r for r in read_check_runs(index.of_type(CHECK_RUN_TYPE)) if r.id not in corrected]
    for acc in readable_acceptances(index.of_type("score:acceptance")):
        acceptance = read_acceptance(acc)
        if (
            acceptance.method != "tdd"
            or acceptance.oracle_policy == "none"
            or _valid_freeze(acceptance.oracle_fields())
        ):
            continue
        phase = _phase_of(records, acceptance.phase)
        if acc["lifecycle_state"] != "active" or (phase and _finished(phase["lifecycle_state"])):
            report["historical"].append(acc["id"])
            continue
        owner = owning_work_item(
            acc["subject"],
            [
                t
                for t in tasks
                if not is_superseded(t["lifecycle_state"])
                and (read_work_item(t).effort, read_work_item(t).phase)
                == (acceptance.effort, acceptance.phase)
            ],
        )
        if owner is not None and _finished(owner["lifecycle_state"]):
            report["historical"].append(acc["id"])
            continue
        report["fresh_proof_required"].append(acc["id"])
    for run in sorted(runs, key=lambda run: record_order(run.record)):
        subject = run.record["subject"]
        if not subject.endswith("-tier2"):
            continue
        phase = current_phase(subject.removesuffix("-tier2"), records)
        if run.evidence_kind != "integration" or (phase and _finished(phase["lifecycle_state"])):
            report["historical"].append(run.id)
            continue
        revision = run.revision
        if not (
            phase
            and phase["payload"].get("effort") == run.effort
            and run.method == "check"
            and run.runner == RUNNER
            and run.criterion_id == subject
            and not run.diff_sha256
            and re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", revision)
        ):
            report["fresh_proof_required"].append(run.id)
            continue
        try:
            resolve_commit(project.project_root, revision)
        except ManifestError:
            report["fresh_proof_required"].append(run.id)
            continue
        canonical = phase["subject"] + "-suite"
        if any(r.record["subject"] == canonical for r in runs):
            report["fresh_proof_required"].append(run.id)
            continue
        ops.append(
            {
                "op": "correct",
                "id": run.id,
                "type": run.record["record_type"],
                "expected_revision": run.record["revision"],
                "subject": canonical,
                "payload": {"criterion_id": canonical},
            }
        )
    report["recoverable"] = [str(op["id"]) for op in ops]
    if apply and ops:
        project.apply_at_snapshot(ops, token)
        report["applied"] = True
    return report
