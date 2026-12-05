from __future__ import annotations

import json
from pathlib import Path

from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.canon.validation import ValidationError
from orchestra.tuner.evidence.bundle import BundleError
from orchestra.tuner.evidence.check_signing import signed_bytes, verify_result
from orchestra.tuner.evidence.evidence_facts import CHECK_RUN_TYPE
from orchestra.tuner.evidence.quarantine_signing import default_branch_signers
from orchestra.tuner.evidence.record_facts import (
    check_run_level_subject,
    check_run_payload,
    check_run_signature,
)


def _read_entries(path: Path) -> list[JsonValue]:
    try:
        document: JsonValue = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise BundleError(f"cannot read {path}: {error}") from error
    if not isinstance(document, list) or not document:
        raise BundleError(f"{path} is not a non-empty list of results")
    return document


def _verified(number: int, entry: JsonValue, signers: bytes) -> JsonObject:
    if not isinstance(entry, dict) or not entry:
        raise BundleError(f"result {number} is not a non-empty object")
    try:
        trusted = verify_result(entry, signers)
    except ValueError as error:
        raise BundleError(f"result {number} cannot be verified: {error}") from error
    if not trusted:
        raise BundleError(f"result {number} has no signature from an allowed signer")
    return entry


def _subject(number: int, payload: JsonObject) -> str:
    subject = check_run_level_subject(payload)
    if not subject:
        raise BundleError(f"result {number} needs a revision, a check, and a criterion_id for it")
    return subject


def ingest_bundle(project: Project, root: Path, bundle: Path) -> list[Record]:
    entries = _read_entries(bundle)
    signers = default_branch_signers(root)
    results = [_verified(number, entry, signers) for number, entry in enumerate(entries, 1)]
    subjects = [_subject(number, payload) for number, payload in enumerate(results, 1)]
    token = project.change_token()
    existing = project.list(CHECK_RUN_TYPE)
    known = {
        signed_bytes(payload)
        for payload in map(check_run_payload, existing)
        if check_run_signature(payload)
    }
    operations: list[JsonObject] = []
    for subject, payload in zip(subjects, results, strict=True):
        body = signed_bytes(payload)
        if body not in known:
            known.add(body)
            operations.append(
                {"op": "create", "type": CHECK_RUN_TYPE, "subject": subject, "payload": payload}
            )
    try:
        project.apply_at_snapshot(operations, token)
    except ValidationError as error:
        raise BundleError(f"a result is not a valid check-run: {error}") from error
    seen = {record["id"] for record in existing}
    return [record for record in project.list(CHECK_RUN_TYPE) if record["id"] not in seen]


def bundle_check_runs(project: Project, bundle: Path) -> list[Record]:
    bodies = {
        signed_bytes(entry) for entry in _read_entries(bundle) if isinstance(entry, dict) and entry
    }
    return [
        record
        for record in project.list(CHECK_RUN_TYPE)
        if check_run_signature(check_run_payload(record))
        and signed_bytes(check_run_payload(record)) in bodies
    ]
