from __future__ import annotations

from collections.abc import Callable, Sequence

from orchestra.canon import record_payload
from orchestra.canon.types import JsonObject, Record
from orchestra.composer.records import IDEA


def idea_rules(
    record: Record | JsonObject, resolve_subject: Callable[[str, str], Record | None]
) -> Sequence[str]:
    if record.get("record_type") != IDEA or record.get("lifecycle_state") == "superseded":
        return []
    payload = record_payload(record)
    kind = payload.get("kind")
    errors: list[str] = []
    if payload.get("status") == "open" and not kind:
        errors.append("an open idea needs a kind")
    labels = payload.get("labels")
    if isinstance(labels, list) and "flake" in labels and kind != "repair":
        errors.append("an idea with the flake label needs kind repair")
    return errors
