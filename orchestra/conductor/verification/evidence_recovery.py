"""Inventory legacy close evidence and recover attributable records for unfinished work."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TypedDict

from orchestra.canon.check_run import CHECK_RUN_TYPE, CheckRun, read_check_runs
from orchestra.canon.index import RecordIndex
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.verification.check import RUNNER
from orchestra.score.lookups import (
    current_phase,
    owning_work_item,
    readable_acceptances,
    record_order,
)
from orchestra.score.planning.acceptance import Acceptance, read_acceptance
from orchestra.score.planning.oracle_policy import parse_freeze
from orchestra.score.planning.work_item import read_work_item
from orchestra.tuner.authoring.oracle_red import is_assertion_level_red
from orchestra.tuner.plugins.manifest import (
    ManifestError,
    hash_oracle_files,
    load_manifest,
    resolve_commit,
)


class RecoveryReport(TypedDict):
    applied: bool
    recoverable: list[str]
    fresh_proof_required: list[str]
    historical: list[str]


def _valid_freeze(payload: JsonObject) -> bool:
    try:
        parse_freeze(payload)
    except ValueError:
        return False
    return True


def _original_freeze(cwd: Path, acceptance: Acceptance, runs: list[CheckRun]) -> JsonObject | None:
    claim_id = acceptance.claim
    if not claim_id:
        return None
    reds = [r for r in runs if r.criterion_id == acceptance.id and r.result == "fail"]
    if len(reds) != 1:
        return None
    red = reds[0]
    revision = red.revision
    if (
        not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", revision)
        or red.recorded_at < acceptance.record["recorded_at"]
        or red.runner != RUNNER
        or red.method != "tdd"
        or red.effort != acceptance.effort
        or red.diff_sha256
        or acceptance.id not in red.informed_by
        or not is_assertion_level_red(red.record)
    ):
        return None
    try:
        claims = [claim for claim in load_manifest(cwd, revision).claims if claim.id == claim_id]
        if len(claims) != 1:
            return None
        claim = claims[0]
        nodes = red.failing_node_ids
        if not nodes or any(node not in claim.tests for node in nodes):
            return None
        frozen: JsonObject = {
            "test_ids": [*claim.tests],
            "oracle_hashes": [
                f"{path}:{digest}" for path, digest in sorted(claim.oracle_hashes.items())
            ],
        }
        if (
            not _valid_freeze(frozen)
            or hash_oracle_files(cwd, revision, list(claim.oracle_hashes)) != claim.oracle_hashes
        ):
            return None
    except (ManifestError, FileNotFoundError):
        return None
    stored = acceptance.oracle_fields()
    if any(stored.get(field) and stored[field] != value for field, value in frozen.items()):
        return None
    return frozen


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
    runs = [
        r for r in read_check_runs(index.of_type(CHECK_RUN_TYPE)) if r.id not in index.corrected
    ]
    for acc in readable_acceptances(index.of_type("score:acceptance")):
        acceptance = read_acceptance(acc)
        if (
            acceptance.method != "tdd"
            or acceptance.oracle_policy == "none"
            or _valid_freeze(acceptance.oracle_fields())
        ):
            continue
        phase = _phase_of(records, acceptance.phase)
        if acc["lifecycle_state"] != "active" or (
            phase and phase["lifecycle_state"] in ("done", "withdrawn", "superseded")
        ):
            report["historical"].append(acc["id"])
            continue
        owner = owning_work_item(
            acc["subject"],
            [
                t
                for t in tasks
                if t["lifecycle_state"] != "superseded"
                and (read_work_item(t).effort, read_work_item(t).phase or None)
                == (acceptance.effort, acceptance.phase)
            ],
        )
        if owner is not None and owner["lifecycle_state"] in ("done", "withdrawn"):
            report["historical"].append(acc["id"])
            continue
        freeze = (
            _original_freeze(project.project_root, acceptance, runs)
            if owner is not None and phase
            else None
        )
        if freeze is None:
            report["fresh_proof_required"].append(acc["id"])
            continue
        ops.append(
            {
                "op": "update",
                "id": acc["id"],
                "type": acc["record_type"],
                "expected_revision": acc["revision"],
                "payload": freeze,
            }
        )
    for run in sorted(runs, key=lambda run: record_order(run.record)):
        subject = run.record["subject"]
        if not subject.endswith("-tier2"):
            continue
        phase = current_phase(subject.removesuffix("-tier2"), records)
        if run.evidence_kind != "integration" or (
            phase and phase["lifecycle_state"] in ("done", "withdrawn", "superseded")
        ):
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
