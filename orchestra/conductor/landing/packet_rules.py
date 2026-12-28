from __future__ import annotations

from collections.abc import Callable, Sequence

from orchestra.canon.lifecycle import is_superseded
from orchestra.canon.sections import body_sections
from orchestra.canon.types import JsonObject, Record
from orchestra.score.planning.repair import (
    PHASE_TYPE,
    REPAIR_TYPE,
    phase_repair_errors,
    repair_errors,
)

PROOF_PACKET = "conductor:proof-packet"
PROOF_SECTIONS = ("Summary", "Verified (Block)", "Surface (Human Eyes)", "Advisory", "Diff")


def conductor_rules(
    record: Record | JsonObject,
    resolve_subject: Callable[[str, str], Record | None],
    referrers: Callable[[str, str, str], list[Record]],
    *,
    for_write: bool = False,
    get_record: Callable[[str], Record | None] | None = None,
) -> Sequence[str]:
    """Require the packet sections on new proof packets; older stored packets keep their shape."""
    record_type = record.get("record_type")
    if record_type == REPAIR_TYPE and not is_superseded(record.get("lifecycle_state")):
        return repair_errors(record, referrers, get_record)
    if record_type == PHASE_TYPE:
        return phase_repair_errors(record, resolve_subject, referrers)
    if not for_write or record.get("record_type") != PROOF_PACKET:
        return []
    body = record.get("body")
    sections = body_sections(body if isinstance(body, str) else "")
    return [
        f"missing required section {name!r}" for name in PROOF_SECTIONS if not sections.get(name)
    ]
