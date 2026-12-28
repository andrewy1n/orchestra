from __future__ import annotations

from collections.abc import Callable, Sequence

from orchestra.canon.field_values import field_value
from orchestra.canon.lifecycle import is_superseded
from orchestra.canon.types import JsonObject, Record
from orchestra.composer.records import AREA, IDEA, PLACEMENT, PRODUCT_ITEM, is_retired_area


def _filled(value: object) -> bool:
    return bool(value.strip()) if isinstance(value, str) else bool(value)


def _is_retired(area: Record | None) -> bool:
    return area is not None and is_retired_area(area)


def _area_errors(
    record: Record | JsonObject,
    resolve_subject: Callable[[str, str], Record | None],
    referrers: Callable[[str, str, str], list[Record]],
) -> list[str]:
    status = field_value(record, "status")
    replaced_by = field_value(record, "replaced_by")
    if status != "retired":
        if _filled(replaced_by):
            return ["an area with replaced_by must be retired"]
        return []
    if not _filled(replaced_by):
        return ["a retired area needs replaced_by"]
    if replaced_by == record.get("subject"):
        return ["replaced_by must not name the area itself"]
    if isinstance(replaced_by, str) and _is_retired(resolve_subject(AREA, replaced_by)):
        return [f"replaced_by names area {replaced_by}, which is retired"]
    return _live_reference_errors(str(record.get("subject")), referrers)


def _live_reference_errors(
    area: str, referrers: Callable[[str, str, str], list[Record]]
) -> list[str]:
    names = [
        f"{found.get('record_type')} {found.get('subject')}"
        for record_type in (PLACEMENT, PRODUCT_ITEM, IDEA)
        for found in referrers(record_type, "area", area)
        if record_type != IDEA or field_value(found, "status") == "open"
    ]
    if not names:
        return []
    return [f"area {area} is still used by {', '.join(sorted(names))}; move them first"]


def _retired_area_errors(
    record: Record | JsonObject, resolve_subject: Callable[[str, str], Record | None]
) -> list[str]:
    name = field_value(record, "area")
    if not isinstance(name, str) or not name.strip():
        return []
    area = resolve_subject(AREA, name)
    if area is None or not _is_retired(area):
        return []
    return [f"area {name} is retired; use {field_value(area, 'replaced_by')}"]


def composer_rules(
    record: Record | JsonObject,
    resolve_subject: Callable[[str, str], Record | None],
    referrers: Callable[[str, str, str], list[Record]],
) -> Sequence[str]:
    if is_superseded(record.get("lifecycle_state")):
        return []
    record_type = record.get("record_type")
    if record_type == AREA:
        return _area_errors(record, resolve_subject, referrers)
    if record_type in (PLACEMENT, PRODUCT_ITEM):
        return _retired_area_errors(record, resolve_subject)
    if record_type != IDEA:
        return []
    kind = field_value(record, "kind")
    errors: list[str] = []
    if field_value(record, "status") == "open" and not kind:
        errors.append("an open idea needs a kind")
    labels = field_value(record, "labels")
    if field_value(record, "status") == "open":
        if kind == "repair":
            errors.append("open idea kind repair is refused; use orchestra repair open")
        if isinstance(labels, list) and "flake" in labels:
            errors.append("open idea label flake is refused; use orchestra repair open")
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
    if status == "open":
        errors.extend(_retired_area_errors(record, resolve_subject))
    return errors
