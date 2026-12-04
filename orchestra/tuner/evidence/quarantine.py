from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date, datetime, timezone

from orchestra.canon.types import Record
from orchestra.tuner.evidence.record_facts import quarantine_facts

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


def _quarantined_check(record: Record, today: date) -> str:
    if record["record_type"] != QUARANTINE_TYPE or record["lifecycle_state"] != "active":
        return ""
    facts = quarantine_facts(record)
    if not facts.approver.strip() or facts.signed_by != facts.approver or not facts.reason.strip():
        return ""
    expires = expiry_date(facts.expires)
    if expires is None or expires < today:
        return ""
    return facts.check if facts.check.strip() else ""


def active_quarantines(records: Iterable[Record], today: date) -> frozenset[str]:
    return frozenset(check for record in records if (check := _quarantined_check(record, today)))
