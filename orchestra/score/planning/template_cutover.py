"""Supersede legacy planning records while installing the current Score schema."""

from __future__ import annotations

import re

from orchestra.canon.errors import StoreError
from orchestra.canon.lifecycle import is_superseded
from orchestra.canon.modules import discover
from orchestra.canon.payload_view import payload_field
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject
from orchestra.score.planning.templates import MILESTONE_GOAL

_OUTCOME = re.compile(r"^##([^\S\n]+)Outcome(?=[^\S\n]*$)", re.MULTILINE)
_GOAL = re.compile(rf"^##[^\S\n]+{MILESTONE_GOAL}(?=[^\S\n]*$)", re.MULTILINE)


def migrate_template_v1(project: Project) -> int:
    token = project.change_token()
    current = project.schemas().versions.get("score")
    target = discover(include_path_overrides=False).get("score")
    if (
        target is None
        or target.version not in ("2.14.0", "2.15.0")
        or current not in ("2.9.0", "2.10.0", "2.11.0", "2.12.0", "2.13.0", "2.14.0", "2.15.0")
    ):
        raise StoreError(
            "template cutover requires Score 2.9.0 through 2.15.0 and installed Score 2.14.0 or 2.15.0"
        )
    needs_template_cutover = current in ("2.9.0", "2.10.0")
    operations: list[JsonObject] = []
    for record in project.records():
        kind = record["record_type"]
        state = record["lifecycle_state"]
        operation: JsonObject = {
            "op": "supersede",
            "id": record["id"],
            "type": kind,
            "expected_revision": record["revision"],
        }
        if kind == "score:blueprint" and state == "active":
            old_version = payload_field(record, "template_version")
            if not needs_template_cutover and type(old_version) is int and old_version == 1:
                continue
            operation["payload"] = {"template_version": 1}
        elif kind == "score:milestone" and not is_superseded(state):
            body = record.get("body") or ""
            updated, outcomes = _OUTCOME.subn(rf"##\1{MILESTONE_GOAL}", body)
            goals = len(_GOAL.findall(body))
            if not needs_template_cutover and goals == 1 and outcomes == 0:
                continue
            if goals or outcomes != 1:
                raise StoreError(
                    f"milestone {record['subject']!r} must have exactly one ## Outcome"
                    f" and no ## {MILESTONE_GOAL} before migration"
                )
            operation["body"] = updated
            operation["transition"] = state
        else:
            continue
        operations.append(operation)
    # The checked-in schema can reach the worktree before the live records are migrated.
    upgrade = (current, target) if operations or needs_template_cutover else None
    project.apply_at_snapshot(operations, token, validate=True, schema_upgrade=upgrade)
    return len(operations)
