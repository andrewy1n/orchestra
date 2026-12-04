"""Shape checks on stored records before the view readers use them."""

from __future__ import annotations

from collections.abc import Sequence

from orchestra.canon.fields import require_envelope, require_text_where_present
from orchestra.canon.types import Record
from orchestra.conductor.workspace_types import ASSESSMENT_TYPE, INTEGRATION_REPORT_TYPE
from orchestra.score.facts.workspace_facts import CONTINUITY_QUESTION_TYPE
from orchestra.score.planning.requirements import SPECIFICATION
from orchestra.tuner.evidence.evidence_facts import FINDING_TYPE

_TEXT_FIELDS = {
    ASSESSMENT_TYPE: ("phase", "requirement", "next"),
    CONTINUITY_QUESTION_TYPE: ("scope",),
    FINDING_TYPE: ("claim",),
    INTEGRATION_REPORT_TYPE: ("phase",),
    SPECIFICATION: ("phase",),
}


def check_record_shapes(records: Sequence[Record]) -> None:
    """Raise RecordShapeError for the first record the view readers cannot use."""
    for record in records:
        require_envelope(record)
        require_text_where_present(record, _TEXT_FIELDS.get(record["record_type"], ()))
