"""Validate records and store invariants against the schema snapshots."""

from __future__ import annotations

import copy
import inspect
import re
from collections.abc import Callable
from contextlib import nullcontext
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple, Protocol

from orchestra.canon.backend import Backend, open_backend
from orchestra.canon.content import CONTENT_TYPE, is_content_digest
from orchestra.canon.errors import StoreError
from orchestra.canon.extensions import scope_registrations
from orchestra.canon.index import SUPERSEDED, RecordIndex
from orchestra.canon.payload_view import payload_field, payload_items
from orchestra.canon.query import RecordQuery
from orchestra.canon.revision import memoize_stored_revisions
from orchestra.canon.schema import SchemaSet, TypeDef, ref_targets
from orchestra.canon.types import JsonObject, JsonValue, Record, get_list
from orchestra.tools.errors import OrchestraError

SubjectKey = tuple[str, str]
ErrorOwner = str | SubjectKey | None
ValidationErrors = dict[ErrorOwner, list[str]]

_ORCHESTRA_DISTRIBUTION = "orchestra"


class ValidationIndex(Protocol):
    def get_record(self, record_id: str) -> Record | None: ...
    def subject_exists(self, record_type: str, subject: str) -> bool: ...
    def resolve_subject(self, record_type: str, subject: str) -> Record | None: ...
    def referrers(self, record_type: str, field: str, value: str) -> list[Record]: ...


class ValidationError(OrchestraError):
    def __init__(self, message: str, code: str = "validation"):
        super().__init__(message)
        self.code = code


class TransitionError(ValidationError):
    def __init__(self, message: str, code: str = "invalid_transition"):
        super().__init__(message, code)


ENVELOPE_REQUIRED = (
    "id",
    "record_type",
    "subject",
    "lifecycle_state",
    "payload",
    "relationships",
    "recorded_at",
    "revision",
)
ENVELOPE_KEYS = frozenset(ENVELOPE_REQUIRED) | {"body", "time", "provenance"}
RELATIONSHIP_KEYS = ("supersedes", "corrects")
SUBJECT = re.compile(r"^\S+$")


def _scalar_ok(kind: JsonValue, value: JsonValue) -> bool:
    if kind == CONTENT_TYPE:
        return is_content_digest(value)
    if kind == "string":
        return isinstance(value, str)
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, bool)


def _enum_values(schemas: SchemaSet, namespace: str, name: JsonValue) -> JsonValue:
    module = schemas.modules.get(namespace, {})
    declared = module.get("enums")
    if isinstance(declared, dict) and isinstance(name, str):
        return declared.get(name)
    return None


def _describe(form: JsonObject, enum_values: JsonValue = None) -> str:
    if "enum_ref" in form:
        return f"one of {enum_values}"
    if "type" in form:
        return form["type"]  # pyright: ignore[reportReturnType]  # Schema forms are validated before value checks.
    if "enum" in form:
        return f"one of {form['enum']}"
    if "ref" in form:
        kind = "id" if form.get("pin") else "subject"
        return f"{kind} of {' or '.join(ref_targets(form))}"
    return f"list of {_describe(form['list'])}"  # pyright: ignore[reportArgumentType]  # Schema forms are validated before value checks.


def _ref_errors(
    schemas: SchemaSet, index: ValidationIndex, form: JsonObject, value: str
) -> str | None:
    targets = ref_targets(form)
    installed = [t for t in targets if t in schemas.types]
    if form.get("pin"):
        found = index.get_record(value)
        if found is not None and found.get("record_type") in installed:
            return None
        what = f"no {' or '.join(targets)} record with id {value!r}"
    else:
        if any(index.subject_exists(t, value) for t in installed):
            return None
        what = f"no {' or '.join(targets)} record with subject {value!r}"
    missing = [t for t in targets if t not in schemas.types]
    if missing and len(missing) == len(targets):
        return f"type {missing[0]} is not installed"
    return what


def value_errors(
    schemas: SchemaSet,
    index: ValidationIndex | None,
    form: JsonObject,
    value: JsonValue,
    path: str,
    *,
    optional: bool = False,
    namespace: str = "",
) -> list[str]:
    enum_values = _enum_values(schemas, namespace, form["enum_ref"]) if "enum_ref" in form else None
    if "enum_ref" in form:
        if isinstance(enum_values, list) and (
            isinstance(value, str)
            and (value in enum_values or (value == "" and bool(form.get("allow_empty"))))
        ):
            return []
    elif "type" in form:
        if _scalar_ok(form["type"], value):
            return []
    elif "enum" in form:
        if isinstance(value, str) and (
            value in form["enum"] or (value == "" and bool(form.get("allow_empty")))  # pyright: ignore[reportOperatorIssue]  # Schema forms are validated before value checks.
        ):
            return []
    elif "ref" in form:
        if isinstance(value, str):
            if value == "":
                return (
                    []
                    if optional or form.get("allow_empty")
                    else [f"{path}: required reference is empty"]
                )
            if index is None:
                return [f"{path}: reference validation requires an index"]
            problem = _ref_errors(schemas, index, form, value)
            return [f"{path}: {problem}"] if problem else []
    else:
        if isinstance(value, list):
            errors: list[str] = []
            for position, item in enumerate(value):
                errors.extend(
                    value_errors(
                        schemas,
                        index,
                        form["list"],  # pyright: ignore[reportArgumentType]  # Schema forms are validated before value checks.
                        item,
                        f"{path}[{position}]",
                        namespace=namespace,
                    )
                )
            return errors
    return [f"{path}: expected {_describe(form, enum_values)}, got {value!r}"]


def payload_errors(
    schemas: SchemaSet,
    index: ValidationIndex | None,
    type_def: TypeDef,
    record: Record | JsonObject,
    *,
    allow_retired: bool,
) -> list[str]:
    payload = record.get("payload")
    label = record["id"]
    if not isinstance(payload, dict):
        return [f"{label}: payload must be an object"]
    errors: list[str] = []
    for key in payload:
        if key not in type_def.fields:
            errors.append(
                f"{label}: payload field {key!r} is not declared by {type_def.record_type}"
            )
    for field, form in type_def.fields.items():
        if field not in payload:
            legacy_optional = record.get("lifecycle_state") == SUPERSEDED and form.get(
                "optional_when_superseded"
            )
            if not form.get("optional") and not legacy_optional:
                errors.append(f"{label}: missing payload field {field!r}")
            continue
        value = payload[field]
        retired = get_list(form, "retired_enum")
        if retired is not None and value in retired:
            if not allow_retired:
                errors.append(f"{label}: payload field {field!r} uses a retired value {value!r}")
            continue
        errors.extend(
            f"{label}: payload field {message}"
            for message in value_errors(
                schemas,
                index,
                form,
                value,
                repr(field),
                optional=bool(form.get("optional")),
                namespace=type_def.namespace,
            )
        )
    return errors


def content_references(type_def: TypeDef, record: Record) -> dict[str, str]:
    return {
        field: value
        for field in type_def.content_fields
        if isinstance(value := payload_field(record, field), str) and is_content_digest(value)
    }


def content_field_errors(type_def: TypeDef, record: Record) -> list[str]:
    errors: list[str] = []
    for field in type_def.content_fields:
        form = type_def.fields[field]
        if field not in dict(payload_items(record)):
            optional = form.get("optional") or (
                record["lifecycle_state"] == SUPERSEDED and form.get("optional_when_superseded")
            )
            if not optional:
                errors.append(f"{record['id']}: missing payload field {field!r}")
        elif not is_content_digest(payload_field(record, field)):
            errors.append(f"{record['id']}: invalid content digest in payload field {field!r}")
    return errors


def section_errors(type_def: TypeDef, record: Record | JsonObject) -> list[str]:
    if not type_def.sections:
        return []
    errors: list[str] = []
    sections = _body_sections(record.get("body") or "")  # pyright: ignore[reportArgumentType]  # Raw JSON envelopes are checked at ingress.
    for name in type_def.sections:
        content = sections.get(name)
        if content is None and record.get("lifecycle_state") == SUPERSEDED:
            alias = type_def.superseded_section_aliases.get(name)
            if alias is not None:
                content = sections.get(alias)
        if content is None:
            errors.append(f"{record['id']}: missing required section {name!r}")
        elif not content.strip():
            errors.append(f"{record['id']}: required section {name!r} is empty")
    return errors


def relationship_errors(
    type_def: TypeDef, index: ValidationIndex | None, record: Record | JsonObject
) -> list[str]:
    label = record["id"]
    relationships = record.get("relationships")
    if not isinstance(relationships, dict):
        return [f"{label}: relationships must be an object"]
    allowed = {
        "supersedes": type_def.lifecycle.supersedable,
        "corrects": type_def.lifecycle.appends_only,
    }
    errors: list[str] = []
    for rel_type, targets in relationships.items():
        if rel_type not in RELATIONSHIP_KEYS or not allowed[rel_type]:
            errors.append(f"{label}: unknown relationship {rel_type!r}")
            continue
        if not isinstance(targets, list) or not all(isinstance(t, str) for t in targets):
            errors.append(f"{label}: relationship {rel_type} must be a list of record ids")
            continue
        for target in targets:
            if isinstance(target, str) and index is not None and index.get_record(target) is None:
                errors.append(f"{label}: unknown relationship target {target!r}")
    return errors


SubjectResolver = Callable[[str, str], Record | None]
RuleReferrers = Callable[[str, str, str], list[Record]]


class _RulePlugin(NamedTuple):
    plugin_id: str
    plugin: object
    copy_inputs: bool
    positional_count: int
    accepts_for_write: bool
    signature_error: BaseException | None
    accepts_get_record: bool = False


def _prepare_rule(plugin_id: str, plugin: object, distribution: str) -> _RulePlugin:
    copy_inputs = distribution != _ORCHESTRA_DISTRIBUTION
    if not callable(plugin):
        return _RulePlugin(plugin_id, plugin, copy_inputs, 0, False, None)
    try:
        parameters = inspect.signature(plugin).parameters
    except Exception as exc:  # noqa: BLE001 -- kept on the plugin and reported by rule_errors
        return _RulePlugin(plugin_id, plugin, copy_inputs, 0, False, exc)
    positional_count = sum(
        param.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        for param in parameters.values()
    )
    return _RulePlugin(
        plugin_id,
        plugin,
        copy_inputs,
        positional_count,
        "for_write" in parameters,
        None,
        "get_record" in parameters,
    )


@lru_cache(maxsize=1)
def _rule_plugins() -> tuple[_RulePlugin, ...]:
    loaded: list[_RulePlugin] = []
    for registration in scope_registrations("canon.rules"):
        descriptor = registration.descriptor
        loaded.append(
            _prepare_rule(descriptor.plugin_id, registration.load(), descriptor.distribution)
        )
    return tuple(loaded)


def supports_incremental_rules() -> bool:
    try:
        return all(not rule.copy_inputs for rule in _rule_plugins())
    # nosemgrep: orchestra.fail-loud-except -- rule_errors reports the plugin load failure
    except Exception:  # noqa: BLE001 -- rule_errors reports the plugin load failure
        # A plugin load failure produces a record-local error in rule_errors.
        return False


def _rule_resolvers(
    index: ValidationIndex | None, *, copy_inputs: bool
) -> tuple[SubjectResolver, RuleReferrers]:
    def resolve_subject(record_type: str, subject: str) -> Record | None:
        if index is None:
            return None
        found = index.resolve_subject(record_type, subject)
        if found is None or not copy_inputs:
            return found
        return copy.deepcopy(found)

    def referrers(record_type: str, field: str, value: str) -> list[Record]:
        if index is None:
            return []
        found = index.referrers(record_type, field, value)
        if not copy_inputs:
            return found
        return [copy.deepcopy(item) for item in found]

    return resolve_subject, referrers


def rule_errors(
    record: Record | JsonObject, index: ValidationIndex | None, *, for_write: bool = False
) -> list[str]:
    label = record.get("id", "<record>")
    try:
        plugins = _rule_plugins()
    except Exception as exc:  # noqa: BLE001 -- returned as a validation error line
        return [f"{label}: rule plugins failed to load: {exc}"]

    resolvers: dict[bool, tuple[SubjectResolver, RuleReferrers]] = {}

    def bound(copy_inputs: bool) -> tuple[SubjectResolver, RuleReferrers]:
        pair = resolvers.get(copy_inputs)
        if pair is None:
            pair = _rule_resolvers(index, copy_inputs=copy_inputs)
            resolvers[copy_inputs] = pair
        return pair

    def copy_record(record_id: str) -> Record | None:
        return copy.deepcopy(index.get_record(record_id)) if index is not None else None

    errors: list[str] = []
    for prepared in plugins:
        plugin = prepared.plugin
        if not callable(plugin):
            errors.append(f"{label}: rule plugin {prepared.plugin_id!r} is not callable")
            continue
        try:
            if prepared.signature_error is not None:
                raise prepared.signature_error
            resolve_subject, referrers = bound(prepared.copy_inputs)
            args = (
                (resolve_subject, referrers)
                if prepared.positional_count >= 3
                else (resolve_subject,)
            )
            kwargs: dict[str, object] = (
                {"for_write": for_write} if prepared.accepts_for_write else {}
            )
            if prepared.accepts_get_record and index is not None:
                kwargs["get_record"] = copy_record if prepared.copy_inputs else index.get_record
            result = plugin(
                copy.deepcopy(record) if prepared.copy_inputs else record, *args, **kwargs
            )
            messages: list[str] = []
            if isinstance(result, (list, tuple)):
                messages = [m for m in result if isinstance(m, str)]  # pyright: ignore[reportUnknownVariableType]  # plugin results are untyped until narrowed
            else:
                raise TypeError("a rule must return a sequence of error strings")
            errors.extend(f"{label}: {message}" for message in messages)
        except Exception as exc:  # noqa: BLE001 -- recorded as a validation error naming the plugin
            errors.append(
                f"{label}: rule plugin {prepared.plugin_id!r} raised {type(exc).__name__}: {exc}"
            )
    return errors


def record_errors(
    schemas: SchemaSet,
    record: Record | JsonObject,
    index: ValidationIndex | None,
    *,
    allow_retired: bool,
    for_write: bool = False,
) -> list[str]:
    label = record.get("id", "<record>")
    missing = [key for key in ENVELOPE_REQUIRED if key not in record]
    if missing:
        return [f"{label}: missing required fields {missing}"]
    unknown = sorted(set(record) - ENVELOPE_KEYS)
    if unknown:
        return [f"{label}: unknown envelope keys {unknown}"]
    record_type = record["record_type"]
    if record_type not in schemas.types:
        return [f"{label}: unknown record type {record_type!r}"]
    type_def = schemas.types[record_type]
    errors: list[str] = []
    if type_def.retired and not allow_retired:
        errors.append(f"{label}: record type {record_type!r} is retired")
    if not isinstance(record["subject"], str) or not SUBJECT.match(record["subject"]):
        errors.append(f"{label}: subject must be a non-empty slug")
    if record["lifecycle_state"] not in type_def.lifecycle.states:
        errors.append(f"{label}: invalid lifecycle state {record['lifecycle_state']!r}")
    errors.extend(payload_errors(schemas, index, type_def, record, allow_retired=allow_retired))
    errors.extend(relationship_errors(type_def, index, record))
    errors.extend(section_errors(type_def, record))
    errors.extend(rule_errors(record, index, for_write=for_write))
    return errors


def validate_record(
    schemas: SchemaSet, record: Record | JsonObject, index: ValidationIndex | None = None
) -> None:
    errors = record_errors(schemas, record, index, allow_retired=False, for_write=True)
    if errors:
        raise ValidationError("; ".join(errors))


def validate_phase_effort(record: Record, schemas: SchemaSet, index: ValidationIndex) -> None:
    type_def = schemas.types[record["record_type"]]
    phase_form = type_def.fields.get("phase")
    effort_form = type_def.fields.get("effort")
    if phase_form is None or effort_form is None:
        return
    if "ref" not in phase_form or "ref" not in effort_form:
        return
    if "score:phase" not in ref_targets(phase_form):
        return
    if "score:effort" not in ref_targets(effort_form):
        return
    payload = record.get("payload")
    phase_subject = payload.get("phase")
    effort_subject = payload.get("effort")
    if not isinstance(phase_subject, str) or not isinstance(effort_subject, str):
        return
    phase = index.resolve_subject("score:phase", phase_subject)
    if phase is None:
        return
    phase_payload = phase.get("payload")
    if phase_payload.get("effort") != effort_subject:
        raise ValidationError(
            f"{record['id']}: phase {phase_subject!r} belongs to a different effort"
        )


_SECTION_HEADING_RE = re.compile(r"^##\s+(.+?)\s*$")


def _body_sections(body: str) -> dict[str, str]:
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in (body or "").splitlines():
        match = _SECTION_HEADING_RE.match(line)
        if match:
            heading: str = match.group(1)
            current = heading
            sections.setdefault(heading, [])
            continue
        if current is not None:
            sections[current].append(line)
    return {name: "\n".join(lines) for name, lines in sections.items()}


def supersede_edge_error(record: Record, target_id: JsonValue, target: Record | None) -> str | None:
    if target is None:
        return f"{record['id']}: relationship target {target_id} missing"
    if target["record_type"] != record["record_type"]:
        return f"{record['id']}: supersedes target {target_id} has different type"
    if target["lifecycle_state"] != SUPERSEDED:
        return f"{record['id']}: supersedes target {target_id} not superseded"
    if target["subject"] != record["subject"]:
        return f"{record['id']}: supersedes successor breaks subject continuity with {target_id}"
    return None


def correct_edge_error(record: Record, target_id: JsonValue, target: Record | None) -> str | None:
    if target is None:
        return f"{record['id']}: corrects target {target_id} missing"
    if target["record_type"] != record["record_type"]:
        return f"{record['id']}: corrects target {target_id} has different type"
    return None


def supersede_count_error(record: Record, count: int) -> str | None:
    if record.get("lifecycle_state") == SUPERSEDED and count != 1:
        return (
            f"{record['id']}: superseded record requires exactly one same-type successor, "
            f"found {count}"
        )
    return None


def correct_count_error(target_id: str, count: int) -> str | None:
    if count > 1:
        return f"{target_id}: occurrence requires exactly one correcting successor, found {count}"
    return None


def _supersede_errors(
    records: list[Record], index: ValidationIndex, bucket: Callable[[str], list[str]]
) -> None:
    counts: dict[str, int] = {}
    for record in records:
        for target_id in (record.get("relationships") or {}).get("supersedes") or []:
            counts[target_id] = counts.get(target_id, 0) + 1
            error = supersede_edge_error(record, target_id, index.get_record(target_id))
            if error:
                bucket(record["id"]).append(error)
    for record in records:
        error = supersede_count_error(record, counts.get(record["id"], 0))
        if error:
            bucket(record["id"]).append(error)


def _correct_errors(
    records: list[Record], index: ValidationIndex, bucket: Callable[[str], list[str]]
) -> None:
    counts: dict[str, int] = {}
    for record in records:
        for target_id in (record.get("relationships") or {}).get("corrects") or []:
            target = index.get_record(target_id)
            error = correct_edge_error(record, target_id, target)
            if error:
                bucket(record["id"]).append(error)
            if target is not None:
                counts[target_id] = counts.get(target_id, 0) + 1
    for target_id, count in counts.items():
        error = correct_count_error(target_id, count)
        if error:
            bucket(target_id).append(error)


def current_errors(
    records: list[Record], schemas: SchemaSet, bucket: Callable[[SubjectKey], list[str]]
) -> None:
    active: dict[tuple[str, str], list[str]] = {}
    for record in records:
        type_def = schemas.types.get(record.get("record_type", ""))
        if type_def is None or type_def.lifecycle.name != "current":
            continue
        if record.get("lifecycle_state") != type_def.lifecycle.initial:
            continue
        active.setdefault((record["record_type"], record["subject"]), []).append(record["id"])
    for (record_type, subject), ids in active.items():
        if len(ids) > 1:
            bucket((record_type, subject)).append(
                f"multiple active {record_type} for subject={subject!r}: {', '.join(ids)}"
            )


def validate_append_only_history(
    backend: Backend, records: list[Record], schemas: SchemaSet, errors: list[str]
) -> None:
    for record in records:
        type_def = schemas.types.get(record.get("record_type", ""))
        if type_def is None or not type_def.lifecycle.appends_only:
            continue
        try:
            exists = backend.history_exists(record["record_type"], record["id"], record["revision"])
        except (ValueError, StoreError) as exc:
            errors.append(f"{record['id']}: invalid append-only history path: {exc}")
            continue
        if not exists:
            errors.append(f"{record['id']}: event record missing create audit snapshot")


def validate_store(
    schemas: SchemaSet,
    records: list[Record] | None = None,
    *,
    store_root: Path | None = None,
    immutability: bool = True,
    backend: Backend | None = None,
    by_owner: ValidationErrors | None = None,
) -> list[str]:
    """Validate a store, collecting errors in order or in the supplied owner buckets."""
    with memoize_stored_revisions():
        return _validate_store(
            schemas,
            records,
            store_root=store_root,
            immutability=immutability,
            backend=backend,
            by_owner=by_owner,
        )


def _validate_store(
    schemas: SchemaSet,
    records: list[Record] | None = None,
    *,
    store_root: Path | None = None,
    immutability: bool = True,
    backend: Backend | None = None,
    by_owner: ValidationErrors | None = None,
) -> list[str]:
    errors: list[str] = []
    if backend is None and store_root is not None:
        backend = open_backend(store_root)
    if backend is not None and records is not None:
        raise ValueError("records cannot be supplied when validating a live store")

    def bucket(owner: ErrorOwner) -> list[str]:
        return errors if by_owner is None else by_owner.setdefault(owner, [])

    owners: dict[str, str] = {}
    with backend.read_transaction() if backend is not None else nullcontext():
        if records is None and backend is not None:
            if by_owner is None:
                records = list(backend.iter_records(errors=errors))
            else:
                faults: dict[str, list[str]] = {}
                records = []
                for owner, record, _ in backend.select_records(RecordQuery(), errors=faults):
                    records.append(record)
                    if "id" in record:
                        owners[record["id"]] = owner
                by_owner.update(faults)

        def record_bucket(record_id: str) -> list[str]:
            return bucket(owners.get(record_id, record_id))

        records = records or []
        index = RecordIndex(records)
        content_checks: dict[str, str | None] = {}
        checked_refs: set[tuple[str, str, str]] = set()

        def check_content(record: Record) -> None:
            if backend is None:
                return
            type_def = schemas.types.get(record.get("record_type", ""))
            if type_def is None:
                return
            label = record.get("id", "<record>")
            for field, digest in content_references(type_def, record).items():
                key = (label, field, digest)
                if key in checked_refs:
                    continue
                checked_refs.add(key)
                if digest not in content_checks:
                    content_checks[digest] = backend.content_issue(digest)
                if (problem := content_checks[digest]) is not None:
                    record_bucket(label).append(f"{label}: payload field {field!r}: {problem}")

        for record in records:
            messages = record_errors(schemas, record, index, allow_retired=True)
            check_content(record)
            if messages:
                record_bucket(record.get("id", "<record>")).extend(messages)
        current_errors(records, schemas, bucket)
        _supersede_errors(records, index, record_bucket)
        _correct_errors(records, index, record_bucket)
        if backend is not None:
            if by_owner is None:
                backend.check_integrity(
                    errors, immutability=immutability, check_content=check_content
                )
                validate_append_only_history(backend, records, schemas, errors)
            else:
                backend.check_integrity(
                    bucket(None),
                    immutability=immutability,
                    record_bucket=bucket,
                    check_content=check_content,
                )
                for record in records:
                    messages: list[str] = []
                    validate_append_only_history(backend, [record], schemas, messages)
                    if messages:
                        record_bucket(record["id"]).extend(messages)
    return errors


def check_transition(type_def: TypeDef, src: str, dest: object) -> None:
    if not type_def.lifecycle.allows(src, dest):
        raise TransitionError(f"invalid transition {src!r} -> {dest!r}")


def reject_supersede_via_update(type_def: TypeDef, dest: object) -> None:
    if dest == SUPERSEDED:
        raise TransitionError(
            "transition to superseded requires the supersede operation", "use_supersede"
        )


def reject_event_mutation(type_def: TypeDef) -> None:
    if type_def.lifecycle.appends_only:
        raise TransitionError("event records cannot be mutated; correct them", "append_only")


def reject_retired_type(type_def: TypeDef) -> None:
    if type_def.retired:
        raise ValidationError(f"record type {type_def.record_type!r} is retired", "retired_type")
