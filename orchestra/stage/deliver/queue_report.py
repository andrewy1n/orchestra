"""Write the current morning report for a queue run."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

from orchestra.canon.types import JsonObject, JsonValue
from orchestra.stage.deliver import job

ACTIONS = {
    "complete": "Review the pull requests.",
    "stop-time": "Start another run to continue pending items.",
    "cancelled": "Start another run when ready.",
    "store-failure": "Restore access to the store, then start another run.",
    "no-quota": "Wait for a runner or select another runner.",
    "post-merge-failed": "Resolve the open post-merge finding before continuing.",
    "environment-failure": "Fix the shared environment problem before continuing.",
    "crash-limit": "Inspect the worker log before retrying.",
    "milestone-active": "Wait for the other milestone run before adding this item again.",
    "phase-failed": "Inspect the phase log and address the blocker.",
    "base-mismatch": "Correct the Landing base before retrying.",
    "migration": "Review the migration and decide whether to merge.",
    "contract-deviation": "Review and resolve the contract deviation.",
    "needs-human": "Review the pull request and decide whether to merge.",
    "sync-failed": "Inspect the milestone sync failure.",
    "sync-conflict": "Resolve the milestone sync conflict.",
    "sync-stale": "Refresh the milestone sync pull request.",
    "plan-refused": "Check the phase outline and planning prerequisites.",
    "report-failed": "Restore write access to the run directory.",
    "ready": "Review the pull request.",
    "merged": "Review the merged pull request.",
}


_PLAN_ACTIONS = {
    "open-decision": "Resolve the open planning decision.",
    "contract-change": "Review the proposed contract change.",
    "invalid-answer": "Inspect the planning job response.",
    "check-failed": "Inspect the blueprint check failures.",
    "job-failed": "Inspect the planning job log.",
    "no-runner": "Wait for a runner or select another runner.",
    "records-changed": "Review the updated records before planning again.",
}

ACTIONS.update(_PLAN_ACTIONS)
ACTIONS.update({f"plan-{reason}": action for reason, action in _PLAN_ACTIONS.items()})


def action(reason: str) -> str:
    return ACTIONS.get(reason, "Inspect the run log and resolve the reported condition.")


def _time(value: float) -> str:
    return datetime.fromtimestamp(value).astimezone().isoformat(timespec="seconds")


def write(
    run_dir: Path,
    entries: list[JsonObject],
    until: float,
    end: float | None,
    reason: str,
    detail: str,
) -> None:
    next_action = action(reason) if reason else "Wait for the worker."
    items: list[JsonValue] = []
    lines = [
        f"# Queue run {run_dir.name}",
        "",
        f"Stop time: {_time(until)}.",
        f"End time: {_time(end)}." if end is not None else "The run is in progress.",
    ]
    if reason:
        lines.extend((f"Queue result: {reason}.", detail, next_action))
    for entry in entries:
        raw = entry.get("result")
        result = raw if isinstance(raw, dict) else {}
        item_reason = str(result.get("reason") or result.get("outcome") or "")
        follow_up = action(item_reason) if item_reason else "Wait for a queue run."
        items.append({**entry, "next_action": follow_up})
        lines.extend(("", f"## {entry['kind']} {entry['slug']}", "", f"Status: {entry['status']}."))
        for field in ("outcome", "reason", "phase", "detail", "url"):
            if value := result.get(field):
                lines.append(f"{field.capitalize()}: {value}")
        if note := entry.get("note"):
            lines.append(str(note))
        lines.append(follow_up)
    job.write_json(
        run_dir / "report.json",
        {
            "run_id": run_dir.name,
            "until": until,
            "ended_at": end,
            "reason": reason,
            "detail": detail,
            "next_action": next_action,
            "items": items,
        },
    )
    temporary = run_dir / ".report.md.tmp"
    temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(temporary, run_dir / "report.md")
