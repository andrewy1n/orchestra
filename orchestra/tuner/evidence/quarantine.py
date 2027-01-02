from __future__ import annotations

import re
import sys
from collections.abc import Iterable
from datetime import UTC, date, datetime
from pathlib import Path

from orchestra.canon.types import Record
from orchestra.tools.errors import ToolError
from orchestra.tuner.evidence.quarantine_signing import SIGNERS_PATH, is_signed_by_approver
from orchestra.tuner.evidence.record_facts import QuarantineFacts, quarantine_facts

QUARANTINE_TYPE = "tuner:quarantine"
_ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def utc_today() -> date:
    return datetime.now(UTC).date()


def expiry_date(text: str) -> date | None:
    if not _ISO_DATE.fullmatch(text):
        return None
    try:
        return date.fromisoformat(text)
    # nosemgrep: orchestra.fail-loud-except -- None marks an invalid date, which is reported
    except ValueError:
        return None


def _warn_ignored(record: Record, field: str, problem: str) -> None:
    print(
        f"warning: quarantine {record['id']} ignored: {field} {problem}",
        file=sys.stderr,
    )


def _disqualification(facts: QuarantineFacts, expires: date | None) -> tuple[str, str] | None:
    if not facts.approver.strip():
        return "approver", "is empty"
    if facts.signed_by != facts.approver:
        return "signed_by", "differs from approver"
    if not facts.reason.strip():
        return "reason", "is empty"
    if expires is None:
        return "expires", "is not a date as YYYY-MM-DD"
    if not facts.check.strip():
        return "check", "is empty"
    if not facts.signature:
        return "signature", "is missing"
    return None


def _candidate(record: Record, today: date) -> QuarantineFacts | None:
    if record["record_type"] != QUARANTINE_TYPE or record["lifecycle_state"] != "active":
        return None
    facts = quarantine_facts(record)
    expires = expiry_date(facts.expires)
    if expires is not None and expires < today:
        return None
    found = _disqualification(facts, expires)
    if found is None:
        return facts
    _warn_ignored(record, *found)
    return None


def active_quarantines(records: Iterable[Record], today: date, root: Path) -> frozenset[str]:
    candidates = [(record, facts) for record in records if (facts := _candidate(record, today))]
    try:
        verified: list[str] = []
        for record, facts in candidates:
            if is_signed_by_approver(facts, root):
                verified.append(facts.check)
            else:
                _warn_ignored(
                    record,
                    "signature",
                    f"does not verify for the approver against {SIGNERS_PATH} "
                    "on the default branch",
                )
        return frozenset(verified)
    except (OSError, ToolError, ValueError) as error:
        print(
            f"warning: no quarantine applied, signatures cannot be verified: "
            f"{type(error).__name__}: {error}",
            file=sys.stderr,
        )
        return frozenset()
