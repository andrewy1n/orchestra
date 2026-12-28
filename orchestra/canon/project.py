"""Open one artifact store for a project directory."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal, NamedTuple

from orchestra.canon import record_payload
from orchestra.canon.backend import Backend, open_backend, sync_backend
from orchestra.canon.content import content_digest
from orchestra.canon.derive import (
    attach_derived_all,
    compute_derived,
    eligible_record_types,
    stored_id,
    with_stored_id,
    with_write_order,
)
from orchestra.canon.errors import (
    ReadOnlyStoreError,
    RecordNotFoundError,
    StaleWriteError,
    StoreError,
    StoreNotInitializedError,
)
from orchestra.canon.incremental import SqlIndex, ValidationChanges, validate_affected
from orchestra.canon.index import SUPERSEDED, RecordIndex
from orchestra.canon.job import refuse_job_write
from orchestra.canon.modules import InstalledModule
from orchestra.canon.payload_view import payload_changed, payload_repaired
from orchestra.canon.query import RecordQuery
from orchestra.canon.record import base_record, normalize_body, now
from orchestra.canon.schema import SchemaError, SchemaSet, TypeDef
from orchestra.canon.types import (
    DerivedValues,
    JsonObject,
    JsonValue,
    MutationResult,
    OperationResult,
    Record,
    RecordChange,
    SuccessResult,
    get_object,
)
from orchestra.canon.validation import (
    ValidationError,
    ValidationErrors,
    check_transition,
    content_references,
    reject_event_mutation,
    reject_retired_type,
    reject_supersede_via_update,
    supports_incremental_rules,
    validate_phase_effort,
    validate_record,
    validate_store,
)
from orchestra.tools.errors import OrchestraError
from orchestra.tools.git import Git

Location = Literal["local", "global"]
CANON_STORE_ENV = "CANON_STORE"
_LOCAL_BINDING = "store-binding.local.json"
_COMMITTED_BINDING = "store-binding.json"
_BINDING_VALUES = frozenset({"local", "global"})


class StoreBindingError(OrchestraError):
    """The selected store is missing, unbound, or not a local/global binding."""


class NoArtifactStoreError(StoreBindingError):
    """No local or global artifact store is bound to a project."""


@dataclass(frozen=True)
class Binding:
    """The binding that won: a local or global place, and where that choice came from.

    `location` is "local" or "global" when the opened directory is that place,
    including an explicit path or CANON_STORE that resolves to one of them.
    An explicit directory that is neither place has `location` None.
    `source` is "argument", "CANON_STORE", the binding file path, or "default".
    """

    location: Location | None
    source: str


_CURRENT_REVISION = "@current"


@dataclass(frozen=True)
class RecordChanges:
    token: str
    records: list[Record]
    deleted: tuple[str, ...]


class NewEvent(NamedTuple):
    subject: str
    payload: JsonObject
    body: str = ""


@dataclass(frozen=True)
class Project:
    """A project root and the single store opened for it."""

    project_root: Path
    store_path: Path
    binding: Binding
    read_only: bool = False

    def config(self) -> JsonObject:
        """Return the current store configuration."""
        return self._backend().load_config()

    def change_token(self) -> str:
        """Return an opaque token that changes on every accepted write, import, and merge."""
        return self._backend().change_token()

    def sync(self, *, wait_limit: float | None = None) -> bool:
        """Sync a remote-backed store with one lock-wait deadline for the full call."""
        return sync_backend(self.store_path, read_only=self.read_only, wait_limit=wait_limit)

    def probe_records(self) -> None:
        """Raise `StoreError` when the first record cannot be read."""
        self._backend().probe_records()

    def schemas(self) -> SchemaSet:
        return self._session()[1]

    def read_content(self, digest: str) -> bytes:
        """Read exact bytes and verify their SHA-256 address."""
        return self._backend().read_content(digest)

    def get(self, record_id: str, record_type: str | None = None) -> Record:
        """Return the stored record. With no type, find the id across record types."""
        store, schemas = self._session()
        return _read_record(store, schemas, record_id, record_type)

    def get_with_write_order(self, record_id: str, record_type: str | None = None) -> Record:
        """Return the stored record with `derived.write_order` attached."""
        store, schemas = self._session()
        with store.read_transaction():
            record = _read_record(store, schemas, record_id, record_type)
            return with_write_order(record, store.write_order(record["id"]))

    def list(self, record_type: str) -> list[Record]:
        """Return every stored record of this type."""
        store, schemas = self._session()
        return store.list_records(schemas.resolve_type(record_type))

    def records(self) -> list[Record]:
        """Return every stored record of every type, each with `derived.write_order`.

        A damaged record whose `id` differs from its store key also has `derived.stored_id`.
        """
        store, _ = self._session()
        return [
            with_stored_id(with_write_order(record, write_order), record_id)
            for record_id, record, write_order in store.iter_ordered_records()
        ]

    def select_records(self, query: RecordQuery) -> list[Record]:
        """Return matching stored records with write order, in store order.

        Use a counter from the current store epoch for changed_after. Records
        present when tracking began are the counter-zero baseline; deleted
        records have no stored row to return.
        """
        store, schemas = self._session()
        return self._select_records(store, self._resolve_query(query, schemas))

    def records_changed_since(self, token: str) -> RecordChanges | None:
        """Return the records changed after `token`, read on one snapshot with the current token.

        Return None when `token` is from another epoch or ahead of the store. The caller then
        reloads every record.
        """
        if not _valid_token(token):
            return None
        store, schemas = self._session()
        with store.read_transaction():
            current = store.change_token()
            counter = _baseline_counter(token, current)
            if counter is None:
                return None
            changed = self._select_records(
                store,
                self._resolve_query(RecordQuery(changed_after=counter), schemas),
            )
            return RecordChanges(current, changed, store.deleted_since(counter))

    def select_for_list(self, query: RecordQuery) -> list[Record]:
        """Attach list output's derived values from the same snapshot as the selection."""
        store, schemas = self._session()
        query = self._resolve_query(query, schemas)
        with store.read_transaction():
            selected = self._select_records(store, query)
            if not selected:
                return selected
            if query == RecordQuery():
                return attach_derived_all(selected, compute_derived(selected, schemas))
            # Dependencies resolve within a type. Inbound relationships can cross types.
            eligible = eligible_record_types(schemas)
            needed = tuple(sorted(eligible.intersection(r["record_type"] for r in selected)))
            context = dict(store.derivation_records(needed))
            context.update((stored_id(record), record) for record in selected)
            return attach_derived_all(selected, compute_derived(list(context.values()), schemas))

    @staticmethod
    def _resolve_query(query: RecordQuery, schemas: SchemaSet) -> RecordQuery:
        if query.record_types is None:
            return query
        return replace(
            query, record_types=tuple(schemas.resolve_type(t) for t in query.record_types)
        )

    @staticmethod
    def _select_records(store: Backend, query: RecordQuery) -> list[Record]:
        return [
            with_stored_id(with_write_order(record, write_order), record_id)
            for record_id, record, write_order in store.select_records(query)
        ]

    def derived(self, records: list[Record] | None = None) -> dict[str, DerivedValues]:
        """Return read-time values (`ready`, `wave`, `referenced_by`, `corrected`) by record id.

        `write_order` is attached by `records()` and `get_with_write_order()`.

        Pass the full record list from `records()` to skip a second read of the store.
        """
        store, schemas = self._session()
        return compute_derived(list(store.iter_records()) if records is None else records, schemas)

    def history(self, record_id: str) -> list[RecordChange]:
        """Return the accepted operations of one record, oldest first.

        `applied_at` is `None` for an operation stored without a time. The time a record
        entered a state is the `applied_at` of the first entry with that state.
        """
        store, _ = self._session()
        chain = store.read_chain(record_id)
        if not chain:
            raise RecordNotFoundError(f"unknown record: {record_id}")
        changes: list[RecordChange] = []
        for op in chain:
            if op.get("outcome") != "accepted":
                continue
            record = op["record"]
            applied_at = op.get("applied_at")
            changes.append(
                {
                    "seq": op["seq"],
                    "kind": op["kind"],
                    "lifecycle_state": record["lifecycle_state"] if record is not None else None,
                    "revision": record["revision"] if record is not None else None,
                    "applied_at": applied_at if isinstance(applied_at, str) else None,
                }
            )
        return changes

    def find(self, record_type: str, subject: str) -> Record | None:
        """Return the latest record of the type with the subject, or None when absent."""
        store, schemas = self._session()
        resolved = schemas.resolve_type(record_type)
        return RecordIndex(store.iter_records(resolved)).resolve_subject(resolved, subject)

    def resolve(self, record_type: str, subject: str) -> Record:
        """Return the latest record of the type with the subject."""
        found = self.find(record_type, subject)
        if found is None:
            raise RecordNotFoundError(f"unknown record: no {record_type} with subject {subject!r}")
        return found

    def validate(self) -> list[str]:
        """Return every validation error in the store."""
        store, schemas = self._session()
        return validate_store(schemas, backend=store)

    def validation_snapshot(self) -> ValidationChanges:
        """Read the change token and all validation errors in the same transaction."""
        store = self._backend()
        with store.read_transaction():
            token = store.change_token()
            config = store.load_config()
            schemas = SchemaSet.load(store, config)
            history = store.history_mark()
            errors: ValidationErrors = {}
            validate_store(schemas, backend=store, by_owner=errors)
            return ValidationChanges(
                token,
                {owner: bucket for owner, bucket in errors.items() if bucket},
                _schema_fingerprint(store, config),
                history,
            )

    def validate_incremental(
        self, token: str | None, schemas: str | None = None, history: int = 0
    ) -> ValidationChanges | None:
        """Recompute errors on one snapshot, or return None for an unusable baseline.

        The change token does not cover schema syncs. When `schemas` is given, the
        baseline is unusable unless it equals the current schema fingerprint.

        Each returned key replaces the previous errors for that owner. Empty lists
        clear errors, including for deleted rows and vanished (type, subject) groups.

        Audit-history writes do not move the change token. `history` is the mark that
        `ValidationChanges.history` returned for the baseline. The default rechecks every
        record whose history changed in this epoch.
        """
        if token is None:
            return None
        store = self._backend()
        with store.read_transaction():
            current = store.change_token()
            counter = _baseline_counter(token, current)
            if counter is None:
                return None
            config = store.load_config()
            fingerprint = _schema_fingerprint(store, config)
            if schemas is not None and schemas != fingerprint:
                return None
            schema_set = SchemaSet.load(store, config)
            # Byte corruption can leave the record change token untouched.
            content_types = tuple(
                name for name, type_def in schema_set.types.items() if type_def.content_fields
            )
            if store.has_content_or_references(content_types):
                return None
            current_history = store.history_mark()
            if token == current and history == current_history:
                return ValidationChanges(current, {}, fingerprint, current_history)
            if not supports_incremental_rules():
                return None
            return ValidationChanges(
                current,
                validate_affected(store, schema_set, counter, history),
                fingerprint,
                current_history,
            )

    def create(
        self,
        *,
        record_type: str,
        subject: str,
        payload: JsonObject,
        body: str | None = None,
        time: JsonValue = None,
        provenance: JsonValue = None,
        content: bytes | None = None,
    ) -> Record:
        """Write one record and any bytes addressed by its schema-declared content fields."""
        self._require_writable()
        store, schemas = self._session()
        with store.transaction():
            return _create_record(
                store,
                schemas,
                record_type=record_type,
                subject=subject,
                payload=payload,
                body=body,
                time=time,
                provenance=provenance,
                content=content,
            )

    def append(self, record_type: str, events: Sequence[NewEvent]) -> list[Record]:
        """Write event records in one transaction. An event cannot refer to another one here."""
        self._require_writable()
        if not events:
            return []
        store, schemas = self._session()
        type_def = schemas.types[schemas.resolve_type(record_type)]
        if not type_def.lifecycle.appends_only:
            raise StoreError(f"{record_type} records are not events; use create")
        with store.transaction():
            index = _write_index(store)
            records = [
                _new_record(
                    store,
                    schemas,
                    type_def,
                    index,
                    subject=subject,
                    payload=payload,
                    body=body,
                )
                for subject, payload, body in events
            ]
            return store.create_records(records, archived=True)

    def update(
        self,
        record_id: str,
        *,
        record_type: str | None = None,
        transition: str | None = None,
        payload: JsonObject | None = None,
        body: str | None = None,
        expected_revision: str | None = _CURRENT_REVISION,
    ) -> Record:
        """Move a record to a new state and merge payload and body changes into it."""
        self._require_writable()
        store, schemas = self._session()
        op: JsonObject = {
            "id": record_id,
            "type": record_type,
            "transition": transition,
            "payload": payload,
            "body": body,
            "expected_revision": expected_revision,
        }
        with store.transaction():
            return _update_record(store, schemas, op)

    def supersede(
        self,
        record_id: str,
        *,
        record_type: str | None = None,
        transition: str | None = None,
        payload: JsonObject | None = None,
        body: str | None = None,
        expected_revision: str | None = _CURRENT_REVISION,
        content: bytes | None = None,
    ) -> MutationResult:
        """Write a successor under a new id, with optional new content bytes."""
        self._require_writable()
        store, schemas = self._session()
        op: JsonObject = {
            "id": record_id,
            "type": record_type,
            "transition": transition,
            "payload": payload,
            "body": body,
            "expected_revision": expected_revision,
        }
        with store.transaction():
            return _supersede_record(store, schemas, op, content=content)

    def correct(
        self,
        record_id: str,
        *,
        record_type: str | None = None,
        payload: JsonObject | None = None,
        body: str | None = None,
        subject: str | None = None,
        expected_revision: str | None = None,
    ) -> MutationResult:
        """Write a correcting successor of an event record. Returns `record` and `predecessor`."""
        self._require_writable()
        store, schemas = self._session()
        op: JsonObject = {
            "id": record_id,
            "type": record_type,
            "payload": payload,
            "body": body,
            "subject": subject,
            "expected_revision": expected_revision,
        }
        with store.transaction():
            return _correct_record(store, schemas, op)

    def apply(self, operations: Iterable[JsonValue]) -> list[OperationResult]:
        """Write each operation and return each result.

        A bad operation is reported and later operations still run. Earlier
        writes are left in place. Create and supersede accept content_base64
        for bytes addressed by a schema-declared payload field.
        """
        self._require_writable()
        store, schemas = self._session()
        results: list[OperationResult] = []
        for index, op in enumerate(operations, start=1):
            result: OperationResult
            try:
                with store.transaction():
                    result = _apply_operation(store, schemas, op)
            except (StoreError, ValidationError) as exc:
                verb = op.get("op") if isinstance(op, dict) else None
                result = {
                    "ok": False,
                    "op": verb,
                    "error": _apply_error_code(exc),
                    "message": str(exc),
                }
            result["line"] = index
            results.append(result)
        return results

    def apply_at_snapshot(
        self,
        operations: Iterable[JsonObject],
        change_token: str,
        *,
        validate: bool = False,
        schema_upgrade: tuple[str, InstalledModule] | None = None,
    ) -> tuple[Record, ...]:
        """Apply a batch atomically and return the resulting records in operation order."""
        self._require_writable()
        store = self._backend()
        with store.transaction():
            if store.change_token() != change_token:
                raise StaleWriteError("store changed since the snapshot")
            config = store.load_config()
            schemas = SchemaSet.load(store, config)
            upgrading_namespace = None
            if schema_upgrade is not None:
                expected_version, module = schema_upgrade
                if schemas.versions.get(module.namespace) != expected_version:
                    raise StaleWriteError(f"{module.namespace} schema changed since the snapshot")
                schemas = SchemaSet({**schemas.modules, module.namespace: module.module})
                upgrading_namespace = module.namespace
            records = tuple(
                _apply_operation(
                    store, schemas, operation, upgrading_namespace=upgrading_namespace
                )["record"]
                for operation in operations
            )
            if validate or schema_upgrade is not None:
                errors = validate_store(schemas, backend=store)
                if errors:
                    raise ValidationError("\n".join(errors))
            if schema_upgrade is not None:
                _, module = schema_upgrade
                previous = store.read_snapshot(module.namespace)
                versions = get_object(config, "schemas")
                assert previous is not None and versions is not None
                new_config: JsonObject = {
                    **config,
                    "schemas": {**versions, module.namespace: module.version},
                }
                try:
                    store.write_snapshot(module.namespace, module.text)
                    store.write_config(new_config)
                except (OSError, StoreError):
                    store.write_snapshot(module.namespace, previous)
                    store.write_config(config)
                    raise
        return records

    def _backend(self) -> Backend:
        return open_backend(self.store_path, read_only=self.read_only)

    def _require_writable(self) -> None:
        refuse_job_write(self.store_path)
        if self.read_only:
            raise ReadOnlyStoreError(f"store opened read-only: {self.store_path}")

    def _session(self) -> tuple[Backend, SchemaSet]:
        store = self._backend()
        config = store.load_config()
        return store, SchemaSet.load(store, config)


def _valid_token(token: str) -> bool:
    return len(token) == 64 and all(char in "0123456789abcdef" for char in token)


def _schema_fingerprint(store: Backend, config: JsonObject) -> str:
    declared = config.get("schemas")
    digest = hashlib.sha256(json.dumps(declared, sort_keys=True).encode())
    if isinstance(declared, dict):
        for namespace in sorted(declared):
            digest.update(json.dumps([namespace, store.read_snapshot(namespace)]).encode())
    return digest.hexdigest()


def _baseline_counter(token: str, current: str) -> int | None:
    if _valid_token(token) and token[:32] == current[:32] and token <= current:
        return int(token[32:], 16)
    return None


def open_store(
    directory: str | Path,
    *,
    store: str | Path | None = None,
    read_only: bool = False,
    allow_missing_replica: bool = False,
) -> Project:
    """Open one store for `directory`. The first match wins; nothing after it is read.

    With `read_only`, the connection cannot write, every write method raises
    `ReadOnlyStoreError`, and a missing database raises `StoreNotInitializedError`
    instead of being created. Sync discovery can opt in to locating a Turso
    store whose replica has not been created yet.
    """
    root = _project_root(directory)
    project = _find_store(root, store, read_only, allow_missing_replica=allow_missing_replica)
    if project is None:
        raise _no_artifact_store(root)
    return project


def find_read_only_store(directory: str | Path) -> Project | None:
    """Return None when the project has no store. A selected store must open successfully."""
    return _find_store(_project_root(directory), None, True)


def _find_store(
    root: Path,
    store: str | Path | None,
    read_only: bool,
    *,
    allow_missing_replica: bool = False,
) -> Project | None:
    if store is not None:
        chosen = Path(store)
        binding = Binding(_location(root, chosen), "argument")
        return _open(root, chosen, binding, read_only, allow_missing_replica=allow_missing_replica)

    if CANON_STORE_ENV in os.environ:
        chosen = Path(os.environ[CANON_STORE_ENV])
        binding = Binding(_location(root, chosen), CANON_STORE_ENV)
        return _open(root, chosen, binding, read_only, allow_missing_replica=allow_missing_replica)

    return _open_bound(root, read_only, allow_missing_replica=allow_missing_replica)


def bound_store_path(directory: str | Path, *, read_only: bool = False) -> Path:
    """Return the store directory that the binding of `directory` names, ignoring CANON_STORE.

    A read-only resolution raises `StoreError` when the store has no ``record_refs``
    schema, instead of installing that schema.
    """
    root = _project_root(directory)
    project = _open_bound(root, read_only)
    if project is None:
        raise _no_artifact_store(root)
    return project.store_path


def _open_bound(
    root: Path, read_only: bool, *, allow_missing_replica: bool = False
) -> Project | None:
    def selected(store: Path, binding: Binding) -> Project:
        return _open(root, store, binding, read_only, allow_missing_replica=allow_missing_replica)

    bound = _binding_file(root)
    if bound is not None:
        path, kind = bound
        metadata = root / ".canon"
        if kind == "global" and _has_config(metadata, read_only):
            config = open_backend(metadata, {}, read_only=read_only).load_config()
            if config.get("backend") == "sqlite":
                return selected(metadata, Binding(kind, str(path)))
        return selected(_place(root, kind), Binding(kind, str(path)))

    local = root / ".canon"
    if _has_config(local, read_only):
        return selected(local, Binding("local", "default"))

    home = _global_store(root)
    if _has_config(home, read_only):
        return selected(home, Binding("global", "default"))
    return None


def _no_artifact_store(root: Path) -> NoArtifactStoreError:
    return NoArtifactStoreError(
        f"No artifact store for {root}: neither {root / '.canon'} nor "
        f"{_global_store(root)} has config.json"
    )


def _project_root(directory: str | Path) -> Path:
    directory = Path(directory)
    if not directory.is_dir():
        return directory.resolve()
    found = Git(directory).find_root()
    return (directory if found is None else found).resolve()


def _global_store(root: Path) -> Path:
    return Path.home() / ".canon" / root.name


def _place(root: Path, kind: Location) -> Path:
    if kind == "local":
        return root / ".canon"
    return _global_store(root)


def _location(root: Path, store: Path) -> Location | None:
    resolved = store.resolve()
    if resolved == (root / ".canon").resolve():
        return "local"
    if resolved == _global_store(root).resolve():
        return "global"
    return None


def _has_config(store: Path, read_only: bool) -> bool:
    return open_backend(store, {}, read_only=read_only).has_config()


def _binding_file(root: Path) -> tuple[Path, Location] | None:
    artifacts = root / ".canon"
    for name in (_LOCAL_BINDING, _COMMITTED_BINDING):
        path = artifacts / name
        if not path.exists():
            continue
        return path, _read_binding(path)
    return None


def _read_binding(path: Path) -> Location:
    source = str(path)
    try:
        data: JsonValue = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise StoreBindingError(f"Cannot read store binding {source}: {exc}") from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise StoreBindingError(f"Invalid store binding JSON in {source}: {exc}") from exc
    if not isinstance(data, dict) or "store" not in data:
        raise StoreBindingError(
            f"Invalid store binding in {source}: expected an object with a store key"
        )
    value = data.get("store")
    if not isinstance(value, str) or value not in _BINDING_VALUES:
        raise StoreBindingError(
            f'Invalid store binding from {source}: expected "local" or "global", got {value!r}'
        )
    return "local" if value == "local" else "global"


def _open(
    root: Path, store: Path, binding: Binding, read_only: bool, *, allow_missing_replica: bool
) -> Project:
    if not _has_config(store, read_only):
        raise StoreBindingError(f"Store selected by {binding.source} at {store} has no config.json")
    if read_only:
        from orchestra.canon.turso_backend import TursoBackend

        reader = open_backend(store, read_only=True)
        if not reader.has_record_collection() and not (
            allow_missing_replica and isinstance(reader, TursoBackend)
        ):
            raise StoreNotInitializedError(
                f"Store at {store} has no database file, and a read-only open does not create one"
            )
    return Project(
        project_root=root, store_path=store.resolve(), binding=binding, read_only=read_only
    )


_OP_KEYS = {
    "create": {"op", "type", "subject", "payload", "body", "time", "provenance", "content_base64"},
    "update": {"op", "id", "type", "transition", "payload", "body", "expected_revision"},
    "supersede": {
        "op",
        "id",
        "type",
        "transition",
        "payload",
        "body",
        "expected_revision",
        "content_base64",
    },
    "correct": {"op", "id", "type", "subject", "payload", "body", "expected_revision"},
}


def _find_record_by_id(store: Backend, schemas: SchemaSet, record_id: str) -> Record | None:
    for record_type in schemas.types:
        if store.record_exists(record_type, record_id):
            return store.read_record(record_type, record_id)
    return None


def _read_record(
    store: Backend, schemas: SchemaSet, record_id: str, type_arg: object | None
) -> Record:
    if type_arg is None:
        found = _find_record_by_id(store, schemas, record_id)
        if found is None:
            raise RecordNotFoundError(f"unknown record: {record_id}")
        return found
    resolved = schemas.resolve_type(type_arg)
    try:
        return store.read_record(resolved, record_id)
    except RecordNotFoundError as exc:
        other = _find_record_by_id(store, schemas, record_id)
        if other is not None and other.get("record_type") != resolved:
            raise RecordNotFoundError(
                f"record {record_id} is {other['record_type']!r}, not {resolved!r}"
            ) from exc
        raise RecordNotFoundError(f"unknown record: {record_id}") from exc


def _payload_object(payload: JsonValue | None) -> JsonObject:
    if payload is None:
        return {}
    if not isinstance(payload, dict):
        raise StoreError("payload must be a JSON object")
    return dict(payload)


def _body_text(body: JsonValue | None) -> str:
    if body is None:
        return ""
    if not isinstance(body, str):
        raise StoreError("body must be a string")
    return body


def _verify_record_content(
    store: Backend, type_def: TypeDef, record: Record, content: bytes | None = None
) -> None:
    digests = set(content_references(type_def, record).values())
    if content is not None:
        digest = content_digest(content)
        if digest not in digests:
            raise ValidationError(f"content digest mismatch: no declared field references {digest}")
        store.write_content(digest, content)
        digests.remove(digest)
    for digest in sorted(digests):
        store.read_content(digest)


def _persist_new(store: Backend, type_def: TypeDef, record: Record) -> Record:
    return store.create_records([record], archived=type_def.lifecycle.appends_only)[0]


def _write_index(store: Backend) -> RecordIndex | SqlIndex:
    if supports_incremental_rules():
        return SqlIndex(store, strict=True)
    return RecordIndex(store.iter_records())


def _require_one_active(
    type_def: TypeDef, index: RecordIndex | SqlIndex, record: Record, ignore: str | None = None
) -> None:
    if type_def.lifecycle.name != "current":
        return
    for other in index.siblings(record["record_type"], record["subject"]).values():
        if other["id"] != ignore and other["lifecycle_state"] == type_def.lifecycle.initial:
            raise ValidationError(
                f"another active {record['record_type']} already exists for "
                f"subject={record['subject']!r}: use `canon supersede --id {other['id']}`"
            )


def _create_record(
    store: Backend,
    schemas: SchemaSet,
    *,
    record_type: object,
    subject: JsonValue | None,
    payload: JsonValue | None,
    body: JsonValue | None = None,
    time: JsonValue = None,
    provenance: JsonValue = None,
    content: bytes | None = None,
) -> Record:
    type_def = schemas.types[schemas.resolve_type(record_type)]
    record = _new_record(
        store,
        schemas,
        type_def,
        _write_index(store),
        subject=subject,
        payload=payload,
        body=body,
        time=time,
        provenance=provenance,
        content=content,
    )
    return _persist_new(store, type_def, record)


def _new_record(
    store: Backend,
    schemas: SchemaSet,
    type_def: TypeDef,
    index: RecordIndex | SqlIndex,
    *,
    subject: JsonValue | None,
    payload: JsonValue | None,
    body: JsonValue | None = None,
    time: JsonValue = None,
    provenance: JsonValue = None,
    content: bytes | None = None,
) -> Record:
    reject_retired_type(type_def)
    if not isinstance(subject, str) or not subject:
        raise StoreError("missing subject")
    record = base_record(
        type_def,
        subject=subject,
        payload=_payload_object(payload),
        record_id=store.new_id(),
        body=_body_text(body),
        time=time,
        provenance=provenance,
    )
    _require_one_active(type_def, index, record)
    validate_record(schemas, record, index)
    validate_phase_effort(record, schemas, index)
    _verify_record_content(store, type_def, record, content)
    return record


def _read_for_update(store: Backend, schemas: SchemaSet, op: JsonObject, *, verb: str) -> Record:
    record_id = op.get("id")
    if not isinstance(record_id, str) or not record_id:
        raise StoreError(f"{verb} requires id")
    return _read_record(store, schemas, record_id, op.get("type") or None)


def _expected_revision(op: JsonObject, old: Record) -> JsonValue | None:
    raw = op.get("expected_revision", _CURRENT_REVISION)
    if raw == _CURRENT_REVISION:
        return old["revision"]
    return raw


def _update_record(store: Backend, schemas: SchemaSet, op: JsonObject) -> Record:
    old = _read_for_update(store, schemas, op, verb="update")
    type_def = schemas.types[old["record_type"]]
    reject_retired_type(type_def)
    src = old["lifecycle_state"]
    transition = op.get("transition")
    dest = transition or src
    reject_event_mutation(type_def)
    if transition:
        reject_supersede_via_update(type_def, dest)
        check_transition(type_def, src, dest)
    assert isinstance(dest, str)
    record = Record(**old)
    record["lifecycle_state"] = dest
    record["recorded_at"] = now()
    if op.get("body") is not None:
        record["body"] = _body_text(op.get("body"))
    if op.get("payload") is not None:
        record["payload"] = _successor_payload(op, old)
    if type_def.supersede_only and (
        payload_changed(old, record)
        or normalize_body(record.get("body") or "") != normalize_body(old.get("body") or "")
    ):
        raise ValidationError(f"{old['record_type']} contents are versioned; use supersede")
    index = _write_index(store)
    validate_record(schemas, record, index)
    validate_phase_effort(record, schemas, index)
    _verify_record_content(store, type_def, record)
    return store.write_record(
        record, expected_revision=_expected_revision(op, old), archive_prior=old
    )


def _carried_body(op: JsonObject, old: Record) -> str:
    if op.get("body") is None:
        return old.get("body") or ""
    return _body_text(op.get("body"))


def _successor_payload(op: JsonObject, old: Record) -> JsonObject:
    return {**record_payload(old), **_payload_object(op.get("payload"))}


def _supersede_record(
    store: Backend,
    schemas: SchemaSet,
    op: JsonObject,
    *,
    upgrading_namespace: str | None = None,
    content: bytes | None = None,
) -> MutationResult:
    old = _read_for_update(store, schemas, op, verb="supersede")
    type_def = schemas.types[old["record_type"]]
    reject_retired_type(type_def)
    reject_event_mutation(type_def)
    transition = op.get("transition")
    upgrading = type_def.namespace == upgrading_namespace
    preserving_state = upgrading and transition == old["lifecycle_state"]
    if not (preserving_state and transition == "withdrawn"):
        check_transition(type_def, old["lifecycle_state"], SUPERSEDED)
    stamp = now()
    successor = base_record(
        type_def,
        subject=old["subject"],
        payload=_successor_payload(op, old),
        record_id=store.new_id(),
        relationships={"supersedes": [old["id"]]},
        body=_carried_body(op, old),
        time=old.get("time"),
        provenance=old.get("provenance"),
        recorded_at=stamp,
    )
    if transition is not None:
        reject_supersede_via_update(type_def, transition)
        if not preserving_state:
            check_transition(type_def, successor["lifecycle_state"], transition)
        assert isinstance(transition, str)
        successor["lifecycle_state"] = transition
    unchanged_body = normalize_body(successor.get("body") or "") == normalize_body(
        old.get("body") or ""
    )
    if not upgrading and not payload_changed(old, successor) and unchanged_body:
        raise ValidationError(
            f"supersede of {old['id']} ({old['subject']}) changes nothing; "
            "the payload and body equal the active revision"
        )
    index = _write_index(store)
    _require_one_active(type_def, index, successor, ignore=old["id"])
    validate_record(schemas, successor, index)
    validate_phase_effort(successor, schemas, index)
    _verify_record_content(store, type_def, successor, content)
    _verify_record_content(store, type_def, old)
    old_updated = payload_repaired(old, successor)
    old_updated["lifecycle_state"] = SUPERSEDED
    old_updated["recorded_at"] = stamp
    predecessor = store.write_record(
        old_updated, expected_revision=_expected_revision(op, old), archive_prior=old
    )
    stored = store.create_record(successor)
    return {"ok": True, "op": "supersede", "record": stored, "predecessor": predecessor}


def _correct_record(store: Backend, schemas: SchemaSet, op: JsonObject) -> MutationResult:
    old = _read_for_update(store, schemas, op, verb="correct")
    if "expected_revision" in op and op["expected_revision"] is not None:
        expected = _expected_revision(op, old)
        if expected != old["revision"]:
            raise StaleWriteError(f"expected {expected}, found {old['revision']}")
    type_def = schemas.types[old["record_type"]]
    reject_retired_type(type_def)
    if not type_def.lifecycle.appends_only:
        raise ValidationError(
            f"{old['record_type']} does not use successor-record correction", "not_correctable"
        )
    index = _write_index(store)
    if index.is_corrected(old["id"]):
        raise ValidationError(f"{old['id']} is already corrected; correct the latest record")
    successor = base_record(
        type_def,
        # Envelope validation aggregates malformed subjects with other record errors.
        subject=op.get("subject") or old["subject"],  # pyright: ignore[reportArgumentType]
        payload=_successor_payload(op, old),
        record_id=store.new_id(),
        relationships={"corrects": [old["id"]]},
        body=_carried_body(op, old),
        time=old.get("time"),
        provenance=old.get("provenance"),
    )
    validate_record(schemas, successor, index)
    validate_phase_effort(successor, schemas, index)
    _verify_record_content(store, type_def, successor)
    stored = _persist_new(store, type_def, successor)
    return {"ok": True, "op": "correct", "record": stored, "predecessor": old}


def _decode_content(op: JsonObject) -> bytes | None:
    if "content_base64" not in op:
        return None
    encoded = op["content_base64"]
    if not isinstance(encoded, str):
        raise ValidationError("content_base64 must be a base64 string")
    try:
        return base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValidationError("invalid base64 content") from exc


def _apply_operation(
    store: Backend,
    schemas: SchemaSet,
    op: JsonValue,
    *,
    upgrading_namespace: str | None = None,
) -> SuccessResult | MutationResult:
    if not isinstance(op, dict):
        raise StoreError("operation must be an object")
    verb = op.get("op")
    if not isinstance(verb, str) or verb not in _OP_KEYS:
        raise StoreError(f"unsupported op {verb!r}; expected one of {list(_OP_KEYS)}")
    unknown = sorted(set(op) - _OP_KEYS[verb])
    if unknown:
        raise StoreError(f"{verb} does not take {unknown}")
    if verb == "create":
        stored = _create_record(
            store,
            schemas,
            record_type=op.get("type"),
            subject=op.get("subject"),
            payload=op.get("payload"),
            body=op.get("body"),
            time=op.get("time"),
            provenance=op.get("provenance"),
            content=_decode_content(op),
        )
        return {"ok": True, "op": "create", "record": stored}
    if verb == "update":
        return {"ok": True, "op": "update", "record": _update_record(store, schemas, op)}
    if verb == "supersede":
        return _supersede_record(
            store,
            schemas,
            op,
            upgrading_namespace=upgrading_namespace,
            content=_decode_content(op),
        )
    return _correct_record(store, schemas, op)


def _apply_error_code(exc: Exception) -> str:
    if isinstance(exc, StaleWriteError):
        return "stale_write"
    if isinstance(exc, ValidationError):
        return "validation"
    if isinstance(exc, SchemaError):
        return "schema"
    message = str(exc)
    if message.startswith("unknown record type") or message.startswith("unsafe record type"):
        return "unknown_type"
    if message.startswith("unknown record"):
        return "not_found"
    if message.startswith("unsupported op"):
        return "unknown_op"
    if message.startswith("ambiguous record type"):
        return "ambiguous_type"
    return "store"
