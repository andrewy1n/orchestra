from __future__ import annotations

from orchestra.canon.types import JsonObject, Record
from orchestra.tuner.evidence.evidence_facts import finding_basis


def _record(record_type: str, payload: JsonObject, subject: str = "s") -> Record:
    return {
        "id": f"<{record_type}:{subject}>",
        "record_type": record_type,
        "subject": subject,
        "payload": payload,
        "lifecycle_state": "active",
        "relationships": {},
        "revision": "r1",
        "recorded_at": "2026-11-01T00:00:00Z",
    }


def test_finding_basis_reads_text() -> None:
    assert finding_basis(_record("tuner:finding", {"basis": "seen"})) == "seen"
