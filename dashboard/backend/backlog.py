"""Promote and dismiss backlog items via the canon library."""

from __future__ import annotations

from dataclasses import dataclass

from orchestra.canon.project import Project
from orchestra.canon.types import JsonValue
from orchestra.composer.records import IDEA as BACKLOG_TYPE
from orchestra.tools.errors import OrchestraError
from orchestra.views.read.snapshot import BacklogItem


class BacklogError(OrchestraError):
    """CLI or validation failure while changing a backlog item."""


class BacklogRefused(BacklogError):
    """Record is not an open backlog item the dashboard can act on."""


@dataclass(frozen=True)
class BacklogResult:
    ok: bool
    message: str = ""


def is_backlog(item: BacklogItem) -> bool:
    record_type = item.record_type or BACKLOG_TYPE
    return record_type == BACKLOG_TYPE and item.status == "open"


def prompt(item: BacklogItem, effort: str | None = None) -> str:
    """Agent prompt to continue with spec (or incidental) after promote."""
    named = effort or item.effort
    return (
        f"Promote backlog item {item.subject} (effort {named}): "
        f"start spec for a new phase, or an incidental work-item if that fits."
    )


DISMISS_REASONS = ("duplicate", "done-elsewhere", "obsolete", "wont-do", "superseded")
REPLACEMENT_REASONS = ("duplicate", "superseded")


def _successor_payload(
    item: BacklogItem,
    status: str,
    *,
    phase: str | None = None,
    reason: str = "",
    replaced_by: str = "",
) -> dict[str, JsonValue]:
    payload: dict[str, JsonValue] = {"effort": item.effort, "status": status}
    if reason:
        payload["dismissed_reason"] = reason
    if replaced_by:
        payload["replaced_by"] = replaced_by
    if item.source:
        payload["source"] = item.source
    chosen = phase if phase is not None else item.phase
    if chosen:
        payload["phase"] = chosen
    return payload


def _supersede(
    target: Project,
    item: BacklogItem,
    status: str,
    *,
    phase: str | None = None,
    reason: str = "",
    replaced_by: str = "",
) -> None:
    if not is_backlog(item):
        raise BacklogRefused(f"cannot act on {item.record_type or 'non-backlog'}")
    operation: dict[str, JsonValue] = {
        "op": "supersede",
        "type": BACKLOG_TYPE,
        "id": item.id,
        "expected_revision": "@current",
        "payload": _successor_payload(
            item, status, phase=phase, reason=reason, replaced_by=replaced_by
        ),
    }
    try:
        (result,) = target.apply([operation])
    except OSError as exc:
        raise BacklogError(f"cannot apply supersede: {exc}") from exc
    if not result["ok"]:
        detail = str(result.get("message") or result.get("error") or "apply failed")
        raise BacklogError(f"supersede --type {BACKLOG_TYPE} failed: {detail.splitlines()[0]}")


def promote_item(target: Project, item: BacklogItem, *, phase: str | None = None) -> None:
    _supersede(target, item, "promoted", phase=phase)


def dismiss_item(
    target: Project, item: BacklogItem, *, reason: str = "", replaced_by: str = ""
) -> None:
    if reason not in DISMISS_REASONS:
        raise BacklogRefused(f"dismiss needs a reason: {', '.join(DISMISS_REASONS)}")
    if reason in REPLACEMENT_REASONS and not replaced_by:
        raise BacklogRefused(f"a reason of {reason} needs replaced_by")
    if replaced_by and reason not in REPLACEMENT_REASONS:
        raise BacklogRefused(f"replaced_by applies only to {' or '.join(REPLACEMENT_REASONS)}")
    _supersede(target, item, "dismissed", reason=reason, replaced_by=replaced_by)
