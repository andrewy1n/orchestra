"""Insert a historical retired record without using a retired-type write."""

from __future__ import annotations

from orchestra.canon.backend import open_backend
from orchestra.canon.index import RecordIndex
from orchestra.canon.project import Project
from orchestra.canon.record import base_record, now
from orchestra.canon.revision import with_revision
from orchestra.canon.types import JsonObject, Record
from orchestra.canon.validation import record_errors, validate_phase_effort


def plant(
    project: Project,
    record_type: str,
    subject: str,
    payload: JsonObject,
    body: str | None = None,
    *,
    lifecycle_state: str | None = None,
    relationships: dict[str, list[str]] | None = None,
) -> Record:
    schemas = project.schemas()
    type_def = schemas.types[record_type]
    if body is None:
        body = "\n\n".join(f"## {name}\n\nText." for name in type_def.sections)
    backend = open_backend(project.store_path)
    record = base_record(
        type_def,
        subject=subject,
        payload=payload,
        record_id=backend.new_id(),
        body=body,
        lifecycle_state=lifecycle_state,
        relationships=relationships,
    )
    index = RecordIndex(list(backend.iter_records()))
    errors = record_errors(schemas, record, index, allow_retired=True)
    if errors:
        raise AssertionError("; ".join(errors))
    validate_phase_effort(record, schemas, index)
    return backend.create_record(with_revision(record))


def succeed(project: Project, old: Record, payload: JsonObject) -> tuple[Record, Record]:
    """Plant the successor a retired supersede would write. Return predecessor, successor."""
    backend = open_backend(project.store_path)
    predecessor: Record = {**old}
    predecessor.pop("derived", None)
    predecessor["lifecycle_state"] = "superseded"
    predecessor["recorded_at"] = now()
    stored = backend.write_record(with_revision(predecessor), expected_revision=old["revision"])
    prior = old.get("payload")
    merged: JsonObject = dict(payload)
    if isinstance(prior, dict):
        merged = {**prior, **payload}
    body = old.get("body")
    successor = plant(
        project,
        old["record_type"],
        old["subject"],
        merged,
        body if isinstance(body, str) else "",
        relationships={"supersedes": [old["id"]]},
    )
    return stored, successor
