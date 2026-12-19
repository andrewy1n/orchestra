"""Shape checks on stored records before the view readers use them."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from orchestra.canon.derive import stored_id
from orchestra.canon.errors import RecordShapeError
from orchestra.canon.fields import envelope_fault, text_fault
from orchestra.canon.lifecycle import is_superseded
from orchestra.canon.types import Record
from orchestra.conductor.workspace_types import ASSESSMENT_TYPE, INTEGRATION_REPORT_TYPE
from orchestra.score.facts.workspace_facts import CONTINUITY_QUESTION_TYPE
from orchestra.score.lookups import corrected_ids
from orchestra.score.planning.requirements import SPECIFICATION
from orchestra.tuner.evidence.evidence_facts import FINDING_TYPE

_TEXT_FIELDS = {
    ASSESSMENT_TYPE: ("phase", "requirement", "next"),
    CONTINUITY_QUESTION_TYPE: ("scope",),
    FINDING_TYPE: ("claim",),
    INTEGRATION_REPORT_TYPE: ("phase",),
    SPECIFICATION: ("phase",),
}


@dataclass(frozen=True)
class CheckedRecords:
    usable: list[Record]
    corrected: set[str]
    skipped: frozenset[str]


def _fault(record_id: str, record: Record) -> RecordShapeError | None:
    return envelope_fault(record, record_id) or text_fault(
        record, _TEXT_FIELDS.get(record["record_type"], ())
    )


def check_record_shapes(records: Sequence[Record]) -> CheckedRecords:
    """Leave out each superseded or corrected record that the view readers cannot use.

    Raise RecordShapeError for any other such record.
    """
    corrected = corrected_ids(records, snapshot=False)
    usable: list[Record] = []
    skipped: set[str] = set()
    for record in records:
        record_id = stored_id(record)
        fault = _fault(record_id, record)
        if fault is None:
            usable.append(record)
        elif not is_superseded(record.get("lifecycle_state")) and record_id not in corrected:
            raise fault
        else:
            skipped.add(record_id)
    return CheckedRecords(usable, corrected, frozenset(skipped))
