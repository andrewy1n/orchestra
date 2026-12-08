from __future__ import annotations

from orchestra.canon.types import Record
from orchestra.tuner.evidence.record_facts import required_text

CHECK_RUN_TYPE = "tuner:check-run"
FINDING_TYPE = "tuner:finding"
OBSERVATION_TYPE = "tuner:investigation-observation"

__all__ = [
    "CHECK_RUN_TYPE",
    "FINDING_TYPE",
    "OBSERVATION_TYPE",
    "finding_basis",
]


def finding_basis(record: Record) -> str:
    return required_text(record, "basis")
