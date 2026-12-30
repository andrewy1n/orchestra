from __future__ import annotations

import sys
from collections.abc import Callable, Iterable
from pathlib import Path

from orchestra.canon.errors import StoreError
from orchestra.canon.project import Project, StoreBindingError
from orchestra.canon.types import JsonObject, Record
from orchestra.canon.workspace import Access, StoreNotReady, Workspace
from orchestra.config.project_config import ProjectConfig
from orchestra.tools.errors import OrchestraError
from orchestra.tuner.evidence.quarantine import (
    QUARANTINE_TYPE,
    active_quarantines,
    expiry_date,
    utc_today,
)
from orchestra.tuner.evidence.quarantine_signing import (
    NAMESPACE,
    SIGNERS_PATH,
    is_signed_by_approver,
    trusted_lines,
    try_sign_quarantine,
)
from orchestra.tuner.evidence.record_facts import quarantine_payload_facts, with_signature
from orchestra.tuner.evidence.signing.sign import SignFailure


class QuarantineRefused(OrchestraError, ValueError):
    pass


def quarantined_from(root: Path, read: Callable[[], Iterable[Record]]) -> frozenset[str]:
    try:
        return active_quarantines(read(), utc_today(), root)
    except (StoreError, StoreBindingError, StoreNotReady, OSError) as error:
        print(
            f"warning: no quarantine applied, the store cannot be read: "
            f"{type(error).__name__}: {error}",
            file=sys.stderr,
        )
        return frozenset()


def read_quarantined(root: Path, store: Path | None) -> frozenset[str]:
    return quarantined_from(
        root, lambda: Workspace.resolve(root, store, Access.READ).open().list(QUARANTINE_TYPE)
    )


def quarantine_payload(
    config: ProjectConfig, *, check: str, reason: str, approver: str, expires: str
) -> JsonObject:
    if check not in config.checks:
        raise QuarantineRefused(f"unknown check: {check}")
    for flag, value in (("reason", reason), ("approver", approver)):
        if not value.strip():
            raise QuarantineRefused(f"--{flag} must not be empty")
    last_day = expiry_date(expires)
    if last_day is None:
        raise QuarantineRefused(f"--expires must be a date as YYYY-MM-DD, got {expires!r}")
    if last_day < utc_today():
        raise QuarantineRefused(f"--expires is in the past: {expires}")
    return {
        "check": check,
        "reason": reason,
        "approver": approver,
        "expires": expires,
        "signed_by": approver,
    }


def require_trusted_line(root: Path, approver: str) -> None:
    if not trusted_lines(root, approver):
        raise QuarantineRefused(
            f"no {NAMESPACE} line for {approver} in {SIGNERS_PATH} on the default branch"
        )


def sign_quarantine(payload: JsonObject, key: Path) -> JsonObject:
    signature = try_sign_quarantine(quarantine_payload_facts(payload), key)
    if isinstance(signature, SignFailure):
        raise QuarantineRefused(f"cannot sign the quarantine: {signature.detail}")
    return with_signature(payload, signature)


def require_verified_signature(root: Path, payload: JsonObject) -> None:
    facts = quarantine_payload_facts(payload)
    if not is_signed_by_approver(facts, root):
        raise QuarantineRefused(
            f"the new signature does not verify for {facts.approver} against "
            f"{SIGNERS_PATH} on the default branch; check --key"
        )


def confirm_on_terminal(check_id: str) -> None:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise QuarantineRefused("levels quarantine needs an interactive terminal")
    print(f"Type {check_id} to quarantine it: ", end="", flush=True)
    if sys.stdin.readline().removesuffix("\n") != check_id:
        raise QuarantineRefused("typed text does not match the check id")


def write_quarantine(project: Project, check: str, payload: JsonObject) -> Record:
    standing = project.find(QUARANTINE_TYPE, check)
    if standing is None or standing["lifecycle_state"] != "active":
        return project.create(record_type=QUARANTINE_TYPE, subject=check, payload=payload)
    return project.supersede(
        standing["id"], payload=payload, expected_revision=standing["revision"]
    )["record"]
