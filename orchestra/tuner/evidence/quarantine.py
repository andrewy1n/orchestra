from __future__ import annotations

import re
import sys
from collections.abc import Iterable
from datetime import date, datetime, timezone
from pathlib import Path

from orchestra.canon.types import Record
from orchestra.tools.errors import ToolError
from orchestra.tuner.evidence.quarantine_signing import is_signed_by_approver
from orchestra.tuner.evidence.record_facts import QuarantineFacts, quarantine_facts

QUARANTINE_TYPE = "tuner:quarantine"
_ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def utc_today() -> date:
    return datetime.now(timezone.utc).date()


def expiry_date(text: str) -> date | None:
    if not _ISO_DATE.fullmatch(text):
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _candidate(record: Record, today: date) -> QuarantineFacts | None:
    if record["record_type"] != QUARANTINE_TYPE or record["lifecycle_state"] != "active":
        return None
    facts = quarantine_facts(record)
    if not facts.approver.strip() or facts.signed_by != facts.approver or not facts.reason.strip():
        return None
    expires = expiry_date(facts.expires)
    if expires is None or expires < today:
        return None
    return facts if facts.check.strip() and facts.signature else None


def active_quarantines(records: Iterable[Record], today: date, root: Path) -> frozenset[str]:
    candidates = [facts for record in records if (facts := _candidate(record, today))]
    try:
        return frozenset(facts.check for facts in candidates if is_signed_by_approver(facts, root))
    except (OSError, ToolError, ValueError) as error:
        print(
            f"warning: no quarantine applied, signatures cannot be verified: "
            f"{type(error).__name__}: {error}",
            file=sys.stderr,
        )
        return frozenset()
