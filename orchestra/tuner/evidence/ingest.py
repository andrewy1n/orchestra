from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from contextlib import suppress
from pathlib import Path
from random import uniform
from time import sleep
from typing import TypeVar

from orchestra.canon.check_run import read_check_runs
from orchestra.canon.errors import StaleWriteError
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.canon.validation import ValidationError
from orchestra.tuner.evidence.bundle import BundleError
from orchestra.tuner.evidence.check_signing import signed_bytes, verify_result
from orchestra.tuner.evidence.evidence_facts import CHECK_RUN_TYPE
from orchestra.tuner.evidence.quarantine_signing import default_branch_signers
from orchestra.tuner.evidence.record_facts import check_run_level_subject, check_run_revision

_T = TypeVar("_T")

STORE_ATTEMPTS = 5


def retry_on_stale_store(attempt: Callable[[], _T]) -> _T:
    """Run `attempt` again from a new read of the store while another process keeps writing."""
    for _ in range(STORE_ATTEMPTS - 1):
        # nosemgrep: orchestra.fail-loud-suppress -- a stale read is retried; the last attempt raises
        with suppress(StaleWriteError):
            return attempt()
        sleep(uniform(0.0, 0.5))
    return attempt()


def _read_entries(path: Path) -> list[JsonValue]:
    try:
        document: JsonValue = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise BundleError(f"cannot read {path}: {error}") from error
    if not isinstance(document, list) or not document:
        raise BundleError(f"{path} is not a non-empty list of results")
    return document


def _verified(label: str, entry: JsonValue, signers: bytes) -> JsonObject:
    if not isinstance(entry, dict) or not entry:
        raise BundleError(f"{label} is not a non-empty object")
    try:
        trusted = verify_result(entry, signers)
    except ValueError as error:
        raise BundleError(f"{label} cannot be verified: {error}") from error
    if not trusted:
        raise BundleError(f"{label} has no signature from an allowed signer")
    return entry


def _subject(label: str, payload: JsonObject) -> str:
    subject = check_run_level_subject(payload)
    if not subject:
        raise BundleError(f"{label} needs a revision, a check, and a criterion_id for it")
    return subject


def _read_results(
    bundle: Path, signers: bytes, revision: str | None
) -> list[tuple[str, JsonObject]]:
    results: list[tuple[str, JsonObject]] = []
    for number, entry in enumerate(_read_entries(bundle), 1):
        label = f"{bundle}: result {number}"
        payload = _verified(label, entry, signers)
        subject = _subject(label, payload)
        found = check_run_revision(payload)
        if revision is not None and found != revision:
            raise BundleError(f"{label} is for revision {found}, not {revision}")
        results.append((subject, payload))
    return results


def ingest_bundles(
    project: Project, root: Path, bundles: Sequence[Path], revision: str | None = None
) -> list[Record]:
    signers = default_branch_signers(root)
    results = [result for bundle in bundles for result in _read_results(bundle, signers, revision)]
    return retry_on_stale_store(lambda: _store_results(project, results))


def _store_results(project: Project, results: Sequence[tuple[str, JsonObject]]) -> list[Record]:
    token = project.change_token()
    existing = project.list(CHECK_RUN_TYPE)
    known = {
        signed_bytes(run.signed_payload()) for run in read_check_runs(existing) if run.signature
    }
    operations: list[JsonObject] = []
    for subject, payload in results:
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
        run.record
        for run in read_check_runs(project.list(CHECK_RUN_TYPE))
        if run.signature and signed_bytes(run.signed_payload()) in bodies
    ]
