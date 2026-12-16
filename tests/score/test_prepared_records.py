from __future__ import annotations

import pytest

from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.verification.evidence.acceptance_amendment import COMMAND_AMENDMENT_KEY
from orchestra.conductor.verification.evidence.head_evidence import EvidenceIndex
from orchestra.score.lookups import (
    PreparedRecordsError,
    cached_object,
    prepare_records,
    records_by_field,
)


def _bare(
    record_id: str,
    record_type: str,
    subject: str,
    payload: JsonObject,
    provenance: JsonObject | None = None,
) -> Record:
    record: Record = {
        "id": record_id,
        "record_type": record_type,
        "subject": subject,
        "payload": payload,
        "lifecycle_state": "recorded",
        "relationships": {},
        "revision": "r",
        "recorded_at": "2026-01-01T00:00:00Z",
        "body": "",
    }
    if provenance is not None:
        record["provenance"] = provenance
    return record


def test_subset_index_does_not_reuse_the_prepared_catalog() -> None:
    check = _bare(
        "check-1",
        "tuner:check-run",
        "p-suite",
        {
            "phase": "p",
            "criterion_id": "p-suite",
            "evidence_kind": "integration",
            "result": "pass",
            "revision": "abc",
            "effort": "e",
            "method": "check",
            "signed_by": "",
        },
    )
    amendment = _bare(
        "amend-1",
        "conductor:assignment-amendment",
        "amend",
        {},
        provenance={COMMAND_AMENDMENT_KEY: "acc-1"},
    )
    acceptance = _bare("acc-1", "score:acceptance", "acc", {})
    full = [check, amendment]
    with prepare_records(full):
        assert EvidenceIndex([check]).command_was_amended(acceptance) is False
        assert EvidenceIndex(full).command_was_amended(acceptance) is True


def test_wrong_evidence_cache_type_raises() -> None:
    check = _bare("check-1", "tuner:check-run", "p-suite", {"phase": "p", "result": "pass"})
    with prepare_records([check]):
        cached_object([check], "evidence-index", lambda: object())
        with pytest.raises(TypeError, match="evidence-index"):
            EvidenceIndex([check])


@pytest.mark.parametrize("prepared", [False, True])
def test_records_by_field_rejects_a_field_the_catalog_does_not_index(prepared: bool) -> None:
    records = [_bare("a", "conductor:landing", "p", {"phase": "p", "result": "blocked"})]
    assert [r["id"] for r in records_by_field(records, "conductor:landing", "phase", "p")] == ["a"]
    with pytest.raises(PreparedRecordsError, match="result"):
        if prepared:
            with prepare_records(records):
                records_by_field(records, "conductor:landing", "result", "blocked")
        else:
            records_by_field(records, "conductor:landing", "result", "blocked")
