"""Supersede legacy planning records while installing the Score 2.11 schema."""

from __future__ import annotations

import re

from orchestra.canon.errors import StoreError
from orchestra.canon.index import SUPERSEDED
from orchestra.canon.modules import discover
from orchestra.canon.payload_view import payload_field
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject

_OUTCOME = re.compile(r"^##([^\S\n]+)Outcome(?=[^\S\n]*$)", re.MULTILINE)


def migrate_template_v1(project: Project) -> int:
    token = project.change_token()
    current = project.schemas().versions.get("score")
    target = discover(include_path_overrides=False).get("score")
    if target is None or target.version != "2.11.0" or current not in ("2.9.0", "2.10.0", "2.11.0"):
        raise StoreError(
            "template cutover requires Score 2.9.0, 2.10.0, or 2.11.0 and installed Score 2.11.0"
        )
    upgrade = (current, target) if current != target.version else None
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
            if upgrade is None and type(old_version) is int and old_version == 1:
                continue
            operation["payload"] = {"template_version": 1}
        elif kind == "score:milestone" and state != SUPERSEDED:
            body = record.get("body") or ""
            updated, count = _OUTCOME.subn(r"##\1Goal", body)
            if not count:
                continue
            operation["body"] = updated
            operation["transition"] = state
        else:
            continue
        operations.append(operation)
    project.apply_at_snapshot(operations, token, validate=True, schema_upgrade=upgrade)
    return len(operations)
