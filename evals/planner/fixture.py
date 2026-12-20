from __future__ import annotations

import base64
import json
import os
import tempfile
import uuid
from collections import deque
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from orchestra.canon.backend import open_backend
from orchestra.canon.content import checked_content
from orchestra.canon.errors import StoreError
from orchestra.canon.index import RecordIndex
from orchestra.canon.modules import discover
from orchestra.canon.record import base_record, prepare_record
from orchestra.canon.revision import with_revision
from orchestra.canon.schema import SchemaSet, TypeDef, ref_targets
from orchestra.canon.sync import init_store
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.canon.validation import (
    ValidationError,
    reject_retired_type,
    validate_phase_effort,
    validate_record,
)
from orchestra.tools import CliTool
from orchestra.tools.git import Git


@dataclass(frozen=True)
class _Ref:
    field: str
    targets: tuple[str, ...]
    value: str
    pinned: bool


class _Canon(CliTool):
    executable = "canon"


@dataclass(frozen=True)
class _Item:
    id: str
    record_type: str
    subject: str
    payload: JsonObject
    body: str
    recorded_at: str
    lifecycle_state: str | None
    relationships: dict[str, list[str]]


@contextmanager
def call_fixture(
    source_repo: Path,
    base_revision: str,
    records: Sequence[Mapping[str, JsonValue]],
    *,
    plan_time: str,
) -> Iterator[tuple[Path, dict[str, str]]]:
    """Yield a detached tree at `base_revision` and a read-only store of records at `plan_time`."""
    if not plan_time:
        raise StoreError("plan_time must be a timestamp")
    scratch = tempfile.TemporaryDirectory(prefix="planner-call-")
    try:
        root = Path(scratch.name)
        tree = _checkout(source_repo, base_revision, root / "tree")
        store = _seed_store(root / "store", records, plan_time)
        yield tree, _environment(store)
    finally:
        scratch.cleanup()


def _checkout(source_repo: Path, base_revision: str, dest: Path) -> Path:
    dest.mkdir(parents=True)
    clone = Git(dest, env=_git_environment())
    clone.text("init", "--quiet")
    clone.text("config", "maintenance.auto", "false")
    clone.text("config", "gc.auto", "0")
    clone.text(
        "fetch", "--quiet", "--depth=1", "--no-tags", str(source_repo.resolve()), base_revision
    )
    clone.text("checkout", "--quiet", "--detach", "FETCH_HEAD")
    for ref in clone.text("for-each-ref", "--format=%(refname)").splitlines():
        if ref:
            clone.text("update-ref", "-d", ref)
    for remote in clone.text("remote").splitlines():
        if remote:
            clone.text("remote", "remove", remote)
    return dest


def _git_environment() -> dict[str, str]:
    git_env = dict(os.environ)
    for name in (
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_COMMON_DIR",
        "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_CEILING_DIRECTORIES",
        "GIT_CONFIG",
        "GIT_CONFIG_PARAMETERS",
        "GIT_CONFIG_COUNT",
    ):
        git_env.pop(name, None)
    for name in tuple(git_env):
        if name.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")):
            git_env.pop(name)
    git_env["GIT_CONFIG_NOSYSTEM"] = "1"
    git_env["GIT_CONFIG_GLOBAL"] = os.devnull
    return git_env


def _environment(store: Path) -> dict[str, str]:
    env = _git_environment()
    # Workspace.resolve selects ORCHESTRA_STORE before CANON_STORE.
    env.pop("ORCHESTRA_STORE", None)
    env["CANON_STORE"] = str(store.resolve())
    env["CANON_READONLY"] = "1"
    return env


def _seed_store(store: Path, records: Sequence[Mapping[str, JsonValue]], plan_time: str) -> Path:
    backend = open_backend(store)
    installed = discover()
    init_store(backend, sorted(installed), installed)
    schemas = SchemaSet.load(backend, backend.load_config())
    items = _items(records, plan_time, backend.new_id)
    blobs = _contents(records, plan_time)
    index = RecordIndex()
    snapshots: list[tuple[Record, bool]] = []
    for item in _order(schemas, items):
        record = _write_item(schemas, index, item)
        index.add(record)
        snapshots.append((record, schemas.types[record["record_type"]].lifecycle.appends_only))
    source = store.parent / "seed-records.jsonl"
    with source.open("w", encoding="utf-8", newline="\n") as output:
        for record, appends_only in sorted(
            snapshots, key=lambda row: (row[0]["record_type"], row[0]["id"])
        ):
            operation = {
                "seq": 1,
                "op_id": uuid.uuid4().hex,
                "kind": "checkpoint",
                "outcome": "accepted",
                "applied_at": record["recorded_at"],
                "record": record,
            }
            envelope: dict[str, object] = {
                "record_type": record["record_type"],
                "record_id": record["id"],
                "seq": 1,
                "op": operation,
            }
            if appends_only:
                envelope["history"] = [record]
            output.write(json.dumps(envelope, ensure_ascii=False, separators=(",", ":")) + "\n")
        for digest, data in blobs:
            output.write(
                json.dumps(
                    {"content": digest, "data": base64.b64encode(data).decode("ascii")},
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
                + "\n"
            )
    result = _Canon(store).attempt(["import", str(source), "--store", str(store)], None)
    if result.returncode != 0:
        raise StoreError(f"canon import failed: {result.stderr.strip()}")
    return store


def _contents(
    records: Sequence[Mapping[str, JsonValue]], plan_time: str
) -> list[tuple[str, bytes]]:
    blobs: dict[str, bytes] = {}
    cutoff = _instant(plan_time)
    for raw in records:
        if "content" not in raw:
            continue
        stamp = raw.get("recorded_at")
        if not isinstance(stamp, str) or _instant(stamp) > cutoff:
            continue
        encoded = raw["content"]
        payload = raw.get("payload")
        digest = payload.get("digest") if isinstance(payload, dict) else None
        if not isinstance(encoded, str) or not isinstance(digest, str):
            raise StoreError("frozen artifact content must include a digest and base64 bytes")
        try:
            data = base64.b64decode(encoded, validate=True)
        except ValueError as exc:
            raise StoreError(f"invalid content encoding for {digest}") from exc
        verified = checked_content(digest, data)
        if isinstance(verified, str):
            raise StoreError(verified)
        if digest in blobs and blobs[digest] != verified:
            raise StoreError(f"conflicting content for {digest}")
        blobs[digest] = verified
    return sorted(blobs.items())


def _items(
    records: Sequence[Mapping[str, JsonValue]], plan_time: str, new_id: Callable[[], str]
) -> list[_Item]:
    chosen: list[_Item] = []
    cutoff = _instant(plan_time)
    for raw in records:
        item = _item(raw, plan_time, new_id)
        if item is not None and _instant(item.recorded_at) <= cutoff:
            chosen.append(item)
    return chosen


def _instant(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise StoreError(f"invalid timestamp {value!r}") from error
    if parsed.tzinfo is None:
        raise StoreError(f"timestamp has no timezone: {value!r}")
    return parsed.astimezone(timezone.utc)


def _item(raw: Mapping[str, JsonValue], plan_time: str, new_id: Callable[[], str]) -> _Item | None:
    record_type = _required_string(raw, "record_type")
    subject = _required_string(raw, "subject")
    payload = _payload(raw.get("payload"), subject)
    body = _optional_string(raw, "body", subject)
    lifecycle_state = _optional_present_string(raw, "lifecycle_state", subject)
    relationships = _relationships(raw.get("relationships"), subject)
    stamp = _stamp(raw, subject, plan_time)
    if stamp is None:
        return None
    record_id = _optional_present_string(raw, "id", subject) or new_id()
    return _Item(
        record_id,
        record_type,
        subject,
        payload,
        body,
        stamp,
        lifecycle_state,
        relationships,
    )


def _required_string(raw: Mapping[str, JsonValue], key: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value:
        raise StoreError(f"frozen record {key} must be a non-empty string")
    return value


def _optional_string(raw: Mapping[str, JsonValue], key: str, subject: str) -> str:
    if key not in raw:
        return ""
    value = raw[key]
    if not isinstance(value, str):
        raise StoreError(f"{subject}: {key} must be a string")
    return value


def _optional_present_string(raw: Mapping[str, JsonValue], key: str, subject: str) -> str | None:
    if key not in raw or raw[key] is None:
        return None
    value = raw[key]
    if not isinstance(value, str) or not value:
        raise StoreError(f"{subject}: {key} must be a non-empty string")
    return value


def _payload(value: JsonValue | None, subject: str) -> JsonObject:
    if not isinstance(value, dict):
        raise StoreError(f"{subject}: payload must be an object")
    return dict(value)


def _relationships(value: JsonValue | None, subject: str) -> dict[str, list[str]]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise StoreError(f"{subject}: relationships must be an object")
    relationships: dict[str, list[str]] = {}
    for kind, targets in value.items():
        if not isinstance(targets, list):
            raise StoreError(f"{subject}: relationship {kind} must be a list of ids")
        ids: list[str] = []
        for target in targets:
            if not isinstance(target, str) or not target:
                raise StoreError(f"{subject}: relationship {kind} must be a list of ids")
            ids.append(target)
        relationships[kind] = ids
    return relationships


def _stamp(raw: Mapping[str, JsonValue], subject: str, plan_time: str) -> str | None:
    if "recorded_at" not in raw:
        raise StoreError(f"{subject}: recorded_at is required")
    stamp = raw["recorded_at"]
    if not isinstance(stamp, str) or not stamp:
        raise StoreError(f"{subject}: recorded_at must be a timestamp")
    if _instant(stamp) > _instant(plan_time):
        return None
    return stamp


def _order(schemas: SchemaSet, items: list[_Item]) -> list[_Item]:
    for item in items:
        if item.record_type not in schemas.types:
            raise ValidationError(f"{item.id}: unknown record type {item.record_type!r}")
    dependents: list[list[int]] = [[] for _ in items]
    incoming = [0] * len(items)
    for index in range(len(items)):
        for dep in _dependencies(schemas, items, index):
            dependents[dep].append(index)
            incoming[index] += 1
    ready: deque[int] = deque(index for index, count in enumerate(incoming) if count == 0)
    order: list[_Item] = []
    placed: set[int] = set()
    while ready:
        index = ready.popleft()
        placed.add(index)
        order.append(items[index])
        for child in dependents[index]:
            incoming[child] -= 1
            if incoming[child] == 0:
                ready.append(child)
    if len(order) != len(items):
        pending = [items[index].subject for index in range(len(items)) if index not in placed]
        raise ValidationError("frozen records contain a reference cycle: " + ", ".join(pending))
    return order


def _dependencies(schemas: SchemaSet, items: list[_Item], owner: int) -> set[int]:
    deps: set[int] = set()
    for ref in _edges(schemas, items[owner]):
        hits = [index for index, item in enumerate(items) if index != owner and _matches(ref, item)]
        if not hits:
            kind = "id" if ref.pinned else "subject"
            names = " or ".join(ref.targets) if ref.targets else "record"
            raise ValidationError(
                f"{items[owner].subject}: {ref.field}: no {names} record with {kind} {ref.value!r}"
            )
        deps.update(hits)
    return deps


def _edges(schemas: SchemaSet, item: _Item) -> list[_Ref]:
    found = _payload_refs(schemas.types[item.record_type], item.payload)
    for kind, targets in item.relationships.items():
        for target in targets:
            found.append(_Ref(f"relationships.{kind}", (), target, True))
    return found


def _payload_refs(type_def: TypeDef, payload: JsonObject) -> list[_Ref]:
    found: list[_Ref] = []
    for field, form in type_def.fields.items():
        if field not in payload:
            continue
        _collect_refs(found, field, form, payload[field])
    return found


def _collect_refs(found: list[_Ref], field: str, form: JsonObject, value: JsonValue) -> None:
    if "ref" in form:
        if isinstance(value, str) and value:
            found.append(_Ref(field, tuple(ref_targets(form)), value, form.get("pin") is True))
        return
    nested = form.get("list")
    if isinstance(nested, dict) and isinstance(value, list):
        for item in value:
            _collect_refs(found, field, nested, item)


def _matches(ref: _Ref, item: _Item) -> bool:
    if ref.targets and item.record_type not in ref.targets:
        return False
    if ref.pinned:
        return item.id == ref.value
    return item.subject == ref.value


def _write_item(schemas: SchemaSet, index: RecordIndex, item: _Item) -> Record:
    type_def = schemas.types[item.record_type]
    reject_retired_type(type_def)
    record = base_record(
        type_def,
        subject=item.subject,
        payload=item.payload,
        record_id=item.id,
        lifecycle_state=item.lifecycle_state or type_def.lifecycle.initial,
        relationships=item.relationships,
        body=item.body,
        recorded_at=item.recorded_at,
    )
    _require_one_active(type_def, index, record)
    validate_record(schemas, record, index)
    validate_phase_effort(record, schemas, index)
    return with_revision(prepare_record(record))


def _require_one_active(type_def: TypeDef, index: RecordIndex, record: Record) -> None:
    if (
        type_def.lifecycle.name != "current"
        or record["lifecycle_state"] != type_def.lifecycle.initial
    ):
        return
    for other in index.by_subject.get((record["record_type"], record["subject"]), []):
        if other["id"] != record["id"] and other["lifecycle_state"] == type_def.lifecycle.initial:
            raise ValidationError(
                f"another active {record['record_type']} already exists for "
                f"subject={record['subject']!r}: use `canon supersede --id {other['id']}`"
            )
