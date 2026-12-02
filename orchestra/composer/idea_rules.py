from __future__ import annotations

from collections.abc import Callable, Sequence

from orchestra.canon.field_values import field_value
from orchestra.canon.types import JsonObject, Record
from orchestra.composer.records import IDEA


def _filled(value: object) -> bool:
    return bool(value.strip()) if isinstance(value, str) else bool(value)


def idea_rules(
    record: Record | JsonObject, resolve_subject: Callable[[str, str], Record | None]
) -> Sequence[str]:
    if record.get("record_type") != IDEA or record.get("lifecycle_state") == "superseded":
        return []
    kind = field_value(record, "kind")
    errors: list[str] = []
    if field_value(record, "status") == "open" and not kind:
        errors.append("an open idea needs a kind")
    labels = field_value(record, "labels")
    if isinstance(labels, list) and "flake" in labels and kind != "repair":
        errors.append("an idea with the flake label needs kind repair")
    status = field_value(record, "status")
    reason = field_value(record, "dismissed_reason")
    if status == "dismissed" and not _filled(reason):
        errors.append("a dismissed idea needs a dismissed_reason")
    if _filled(reason) and status != "dismissed":
        errors.append("an idea with a dismissed_reason must be dismissed")
    replaced_by = field_value(record, "replaced_by")
    if reason in ("duplicate", "superseded") and not _filled(replaced_by):
        errors.append(f"a dismissed_reason of {reason} needs replaced_by")
    if _filled(replaced_by) and reason not in ("duplicate", "superseded"):
        errors.append("replaced_by needs a dismissed_reason of duplicate or superseded")
    if _filled(replaced_by) and replaced_by == record.get("subject"):
        errors.append("replaced_by must not name the idea itself")
    if _filled(field_value(record, "effort")) and _filled(field_value(record, "area")):
        errors.append("an idea has an effort or an area, not both")
    return errors
