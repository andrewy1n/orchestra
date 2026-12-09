from __future__ import annotations

from collections.abc import Callable, Sequence

from orchestra.canon.sections import body_sections
from orchestra.canon.types import JsonObject, Record

PROOF_PACKET = "conductor:proof-packet"
PROOF_SECTIONS = ("Summary", "Verified (Block)", "Surface (Human Eyes)", "Advisory", "Diff")


def conductor_rules(
    record: Record | JsonObject,
    _resolve_subject: Callable[[str, str], Record | None],
    *,
    for_write: bool = False,
) -> Sequence[str]:
    """Require the packet sections on new proof packets; older stored packets keep their shape."""
    if not for_write or record.get("record_type") != PROOF_PACKET:
        return []
    body = record.get("body")
    sections = body_sections(body if isinstance(body, str) else "")
    return [
        f"missing required section {name!r}" for name in PROOF_SECTIONS if not sections.get(name)
    ]
