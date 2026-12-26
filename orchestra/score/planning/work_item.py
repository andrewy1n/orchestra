from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Literal

from orchestra.canon import record_payload
from orchestra.canon.errors import RecordShapeError
from orchestra.canon.fields import optional_text_list, required_text
from orchestra.canon.lifecycle import is_superseded
from orchestra.canon.typed_cache import cache_typed_record
from orchestra.canon.types import JsonObject, JsonValue, Record

WORK_ITEM_TYPE = "score:work-item"
LEGACY_DISPATCH_SIZE: Literal["M"] = "M"
Executor = Literal["inline", "subagent"]
TaskSize = Literal["XS", "S", "M", "L", "XL"]

_PLAN_FIELDS = (
    "title",
    "kind",
    "executor",
    "requirements",
    "decisions",
    "depends_on",
    "size",
    "estimate_minutes",
    "profile",
    "needs",
)


@dataclass(frozen=True)
class WorkItem:
    """An absent executor leaves the choice to the wave policy; a blank one is refused.

    Absent requirements link no requirements. An absent size marks a legacy
    unsized item dispatched as LEGACY_DISPATCH_SIZE; a blank size is refused. An absent estimate is unknown.
    """

    id: str
    subject: str
    lifecycle_state: str
    title: str
    assignee: str
    effort: str
    phase: str | None
    kind: str | None
    executor: Executor | None
    requirements: tuple[str, ...]
    touches: tuple[str, ...]
    decisions: tuple[str, ...]
    source_reviews: tuple[str, ...]
    depends_on: tuple[str, ...]
    size: TaskSize | None
    estimate_minutes: int | None
    profile: str | None
    needs: tuple[str, ...]
    attempts: int
    write_root: str
    dispatch_id: str | None
    dispatch_started_at: str | None
    record: Record

    def plan_fields(self) -> dict[str, JsonValue]:
        """The stored task-plan fields; an absent field stays absent so fingerprints hold."""
        payload = record_payload(self.record)
        return {key: payload[key] for key in _PLAN_FIELDS if key in payload}

    def dispatch_size(self) -> TaskSize:
        return LEGACY_DISPATCH_SIZE if self.size is None else self.size


def work_item_slug_problem(slug: str) -> str:
    if slug.startswith(("fix-", "verify-")):
        return f"work item {slug}: fix-* and verify-* work items are not allowed"
    return ""


def dispatch_size(value: str | None) -> TaskSize | None:
    """The size a task dispatches at, or None when the stored value is not a size."""
    if value is None:
        return LEGACY_DISPATCH_SIZE
    if value == "XS" or value == "S" or value == "M" or value == "L" or value == "XL":
        return value
    return None


@cache_typed_record(WorkItem)
def read_work_item(record: Record) -> WorkItem:
    payload = record_payload(record)
    attempts = _optional_integer(record, payload, "attempts")
    return WorkItem(
        id=record["id"],
        subject=record["subject"],
        lifecycle_state=record["lifecycle_state"],
        title=required_text(record, payload, "title"),
        assignee=required_text(record, payload, "assignee"),
        effort=required_text(record, payload, "effort"),
        phase=work_item_phase(record),
        kind=_optional_string(record, payload, "kind"),
        executor=_read_executor(record, payload),
        requirements=optional_text_list(record, payload, "requirements"),
        touches=optional_text_list(record, payload, "touches"),
        decisions=optional_text_list(record, payload, "decisions"),
        source_reviews=optional_text_list(record, payload, "source_reviews"),
        depends_on=optional_text_list(record, payload, "depends_on"),
        size=_read_size(record, payload),
        estimate_minutes=_optional_integer(record, payload, "estimate_minutes"),
        profile=_optional_string(record, payload, "profile"),
        needs=optional_text_list(record, payload, "needs"),
        attempts=0 if attempts is None else attempts,
        write_root=_optional_string(record, payload, "write_root") or "",
        dispatch_id=_optional_string(record, payload, "dispatch_id"),
        dispatch_started_at=_optional_string(record, payload, "dispatch_started_at"),
        record=record,
    )


def work_item_phase(record: Mapping[str, JsonValue] | Record) -> str | None:
    """The phase alone, for a caller that may hold a work-item without its required fields."""
    payload = record.get("payload")
    if not isinstance(payload, dict) or "phase" not in payload:
        raise RecordShapeError(str(record.get("id")), "phase", "is required")
    value = payload["phase"]
    if not isinstance(value, str):
        raise RecordShapeError(str(record.get("id")), "phase", "must be a string")
    return value or None


def readable_work_items(records: Iterable[Record]) -> list[Record]:
    """`records` without bad superseded work-items; any other bad work-item raises."""
    kept: list[Record] = []
    for record in records:
        if record["record_type"] == WORK_ITEM_TYPE:
            try:
                read_work_item(record)
            except RecordShapeError:
                if not is_superseded(record["lifecycle_state"]):
                    raise
                continue
        kept.append(record)
    return kept


def _optional_string(record: Record, payload: JsonObject, field: str) -> str | None:
    return required_text(record, payload, field) if field in payload else None


def _read_size(record: Record, payload: JsonObject) -> TaskSize | None:
    value = _optional_string(record, payload, "size")
    if value is None:
        return None
    size = dispatch_size(value)
    if size is None:
        raise RecordShapeError(record["id"], "size", "must be XS, S, M, L or XL")
    return size


def _read_executor(record: Record, payload: JsonObject) -> Executor | None:
    value = _optional_string(record, payload, "executor")
    if value is None:
        return None
    if value == "inline" or value == "subagent":
        return value
    raise RecordShapeError(record["id"], "executor", "must be inline or subagent")


def _optional_integer(record: Record, payload: JsonObject, field: str) -> int | None:
    if field not in payload:
        return None
    value = payload[field]
    if isinstance(value, bool) or not isinstance(value, int):
        raise RecordShapeError(record["id"], field, "must be an integer")
    return value
