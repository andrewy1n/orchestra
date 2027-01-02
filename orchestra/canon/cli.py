"""canon command line."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn, TypeVar

from orchestra.tools.errors import OrchestraError

if TYPE_CHECKING:
    from orchestra.canon.project import Project
    from orchestra.canon.registry import RegisteredProject
    from orchestra.canon.schema import TypeDef
    from orchestra.canon.store_commands import Recoverer, Scanner
    from orchestra.canon.types import JsonObject, JsonValue, Record
    from orchestra.canon.workspace import StoreNotReady
    from orchestra.tools.command_kit import Command

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_STALE = 2
EXIT_TRANSITION = 3
EXIT_VALIDATION = 4


def commands(*, scan: Scanner, recover: Recoverer) -> list[Command]:
    from orchestra.canon.store_commands import commands

    return [*commands(scan=scan, recover=recover), *_project_commands()]


def run_project_add(args: argparse.Namespace) -> int:
    from orchestra.canon.registry import RegistryError, add_project
    from orchestra.tools.command_kit import CommandError

    directory = Path(args.directory).expanduser() if args.directory else Path.cwd()
    try:
        added = add_project(directory, project_id=args.id, name=args.name)
    except RegistryError as error:
        raise CommandError(str(error)) from error
    print(f"{added.id}\t{added.name}\t{added.root}")
    return 0


def _project_fault(entry: RegisteredProject) -> str:
    from orchestra.canon.errors import UnmigratedStoreError
    from orchestra.canon.registry import STORE_FAILURES

    try:
        entry.open(read_only=True).probe_records()
    # nosemgrep: orchestra.fail-loud-except -- an unmigrated store is not a project fault
    except UnmigratedStoreError:
        return ""
    except STORE_FAILURES as error:
        return str(error)
    return ""


def run_project_list(args: argparse.Namespace) -> int:
    from orchestra.canon.registry import RegistryError, registered_projects
    from orchestra.tools.command_kit import CommandError

    try:
        rows = [(entry, _project_fault(entry)) for entry in registered_projects()]
    except RegistryError as error:
        raise CommandError(str(error)) from error
    if args.json:
        _emit_json(
            [
                {"id": entry.id, "name": entry.name, "root": str(entry.root), "error": fault}
                for entry, fault in rows
            ]
        )
        return 0
    for entry, fault in rows:
        suffix = f"\tunavailable: {fault}" if fault else ""
        print(f"{entry.id}\t{entry.name}\t{entry.root}{suffix}")
    return 0


def run_project_remove(args: argparse.Namespace) -> int:
    from orchestra.canon.registry import RegistryError, remove_project
    from orchestra.tools.command_kit import CommandError

    try:
        removed = remove_project(args.id)
    except RegistryError as error:
        raise CommandError(str(error)) from error
    print(f"removed {removed.id}; its repo and store are unchanged")
    return 0


def _configure_project_add(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("directory", nargs="?", default=None, help="Repo directory (default: cwd)")
    parser.add_argument("--id", default=None, help="Permanent id (default: from the repo name)")
    parser.add_argument("--name", default=None, help="Display name (default: the repo name)")


def _configure_project_list(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", help="Print the projects as JSON")


def _configure_project_remove(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("id", help="Project id")


def _project_commands() -> list[Command]:
    from orchestra.tools.command_kit import Command

    return [
        Command(
            "project",
            "Register the projects that the dashboard can switch between",
            children=(
                Command("add", "Register a repo", _configure_project_add, run_project_add),
                Command(
                    "list",
                    "Print each registered project and whether its store opens",
                    _configure_project_list,
                    run_project_list,
                ),
                Command(
                    "remove",
                    "Forget a project and leave its repo and store alone",
                    _configure_project_remove,
                    run_project_remove,
                ),
            ),
        )
    ]


class CanonArgs(argparse.Namespace):
    root_given: bool = False
    body: str | None
    body_file: str | None
    body_only: bool
    command: str
    content_field: str | None
    content_file: Path | None
    desc: bool
    exact_subject: bool
    expected_revision: str | None
    field: str | None
    fields: str | None
    file: str | None
    format: str
    full: bool
    func: Callable[[CanonArgs], int] | None
    grep: str | None
    has_inbound: list[str]
    id: str | None
    input: str | None
    keep: int
    limit: int | None
    migrate: bool
    namespace: str | None
    namespace_map: list[str]
    order_by: str | None
    out: str | None
    payload: str | None
    payload_file: str | None
    read_only: bool
    rename_subject: list[str]
    root: str | Path | None
    schemas: str | None
    schemas_command: str | None
    set_values: list[str]
    since: str | None
    source: str | None
    state: str | None
    store: str | None
    subject: str | None
    transition: str | None
    type: str | None
    until: str | None
    where: list[str]


_T = TypeVar("_T")


def _required(value: _T | None) -> _T:
    if value is None:
        raise ValueError("required command argument is missing")
    return value


_CURRENT_REVISION = "@current"
MUTATING_COMMANDS = frozenset(
    {"create", "update", "supersede", "correct", "apply", "init", "merge", "import", "sync"}
)
MUTATING_SCHEMA_COMMANDS = frozenset({"sync", "add"})
_TRANSITION_CODES = frozenset({"invalid_transition", "use_supersede", "append_only"})


def _is_read_only(args: CanonArgs) -> bool:
    """--read-only, else $CANON_READONLY=1.

    Checked once in main() before any command dispatch, so a refused command
    never opens the store, reads stdin, or touches the filesystem at all.
    """
    if getattr(args, "read_only", False):
        return True
    return os.environ.get("CANON_READONLY") == "1"


def _refuses_write(args: CanonArgs) -> bool:
    if args.command in MUTATING_COMMANDS:
        return True
    return args.command == "schemas" and args.schemas_command in MUTATING_SCHEMA_COMMANDS


def _emit_json(data: object) -> None:
    print(json.dumps(data, indent=2))


def _load_payload(raw: str | None) -> JsonObject:
    from orchestra.canon.errors import StoreError

    if not raw:
        return {}
    data: JsonValue = json.loads(raw)
    if not isinstance(data, dict):
        raise StoreError("payload must be a JSON object")
    return data


def _load_payload_args(args: CanonArgs) -> JsonObject:
    from orchestra.canon.errors import StoreError

    payload: JsonObject = {}
    payload_file = getattr(args, "payload_file", None)
    if payload_file:
        try:
            raw = sys.stdin.read() if payload_file == "-" else Path(payload_file).read_text()
        except OSError as exc:
            raise StoreError(f"cannot read --payload-file {payload_file!r}: {exc}") from exc
        payload.update(_load_payload(raw))
    payload.update(_load_payload(getattr(args, "payload", None)))
    set_values: list[str] = getattr(args, "set_values", None) or []
    for item in set_values:
        if "=" not in item:
            raise StoreError(f"invalid --set {item!r}; expected key=value")
        key, value = item.split("=", 1)
        if not key:
            raise StoreError(f"invalid --set {item!r}; key must not be empty")
        try:
            payload[key] = json.loads(value)
        except json.JSONDecodeError:
            payload[key] = value
    return payload


class _BodyArgError(OrchestraError):
    pass


def _resolve_body(args: CanonArgs) -> tuple[bool, str]:
    """Return (flag_was_given, text). Distinguishes an absent flag from --body ""."""
    body = getattr(args, "body", None)
    body_file = getattr(args, "body_file", None)
    if body is not None and body_file is not None:
        raise _BodyArgError("--body and --body-file are mutually exclusive")
    if body is not None:
        return True, body
    if body_file is not None:
        if body_file == "-":
            return True, sys.stdin.read()
        try:
            return True, Path(body_file).read_text()
        except OSError as exc:
            raise _BodyArgError(f"cannot read --body-file {body_file!r}: {exc}") from exc
    return False, ""


_TABLE_DEFAULT_FIELDS = (
    "id",
    "record_type",
    "subject",
    "lifecycle_state",
    "revision",
)


def _as_mapping(value: object) -> Mapping[object, object] | None:
    if isinstance(value, dict):
        return value  # pyright: ignore[reportUnknownVariableType]  # JSON mappings have arbitrary runtime key and value types
    return None


def _row_values(record: Mapping[str, object], fields: list[str]) -> list[str]:
    values: list[str] = []
    for field in fields:
        if field in record:
            value: object = record[field]
        else:
            value = record
            for part in field.split("."):
                nested = _as_mapping(value)
                if nested is None or part not in nested:
                    value = None
                    break
                value = nested[part]
        if value is None:
            values.append("")
        elif isinstance(value, (dict, list)):
            values.append(json.dumps(value, sort_keys=True))
        else:
            values.append(str(value))
    return values


def _emit_table(records: Sequence[Mapping[str, object]], *, fields: str | None) -> None:
    cols: list[str]
    if fields:
        cols = [field.strip() for field in fields.split(",") if field.strip()]
    elif records:
        # Prefer stable compact columns when present; else union of keys.
        cols = [c for c in _TABLE_DEFAULT_FIELDS if any(c in record for record in records)]
        if not cols:
            cols = sorted({key for record in records for key in record})
    else:
        cols = list(_TABLE_DEFAULT_FIELDS)
    rows = [_row_values(record, cols) for record in records]
    widths = [len(col) for col in cols]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))
    header = "  ".join(col.ljust(widths[i]) for i, col in enumerate(cols))
    print(header)
    for row in rows:
        print("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)))


def _emit_tsv(records: Sequence[Mapping[str, object]], *, fields: str | None) -> None:
    cols: list[str]
    if fields:
        cols = [field.strip() for field in fields.split(",") if field.strip()]
    elif records:
        cols = [c for c in _TABLE_DEFAULT_FIELDS if any(c in record for record in records)]
        if not cols:
            cols = sorted({key for record in records for key in record})
    else:
        cols = list(_TABLE_DEFAULT_FIELDS)
    print("\t".join(cols))
    for record in records:
        print("\t".join(_row_values(record, cols)))


def _error_response(exc: Exception) -> tuple[JsonObject, int]:
    from orchestra.canon.errors import (
        PartialStoreError,
        StaleWriteError,
        StoreError,
        StoreLockError,
        StoreNotInitializedError,
    )
    from orchestra.canon.project import StoreBindingError
    from orchestra.canon.schema import SchemaError
    from orchestra.canon.validation import ValidationError
    from orchestra.canon.workspace import StoreNotReady

    message = str(exc)
    if isinstance(exc, StaleWriteError):
        return {"error": "stale_write", "message": message}, EXIT_STALE
    if isinstance(exc, ValidationError):
        code = exc.code
        return {"error": code, "message": message}, (
            EXIT_TRANSITION if code in _TRANSITION_CODES else EXIT_VALIDATION
        )
    if isinstance(exc, SchemaError):
        return {"error": "schema", "message": message}, EXIT_VALIDATION
    if isinstance(exc, StoreNotReady):
        return {"error": "store_not_ready", "message": message}, EXIT_ERROR
    if isinstance(exc, (StoreNotInitializedError, PartialStoreError, StoreBindingError)):
        return {"error": "store_not_ready", "message": message}, EXIT_ERROR
    if isinstance(exc, StoreLockError):
        return {"error": "locked", "message": message}, EXIT_ERROR
    if isinstance(exc, _MissingTarget):
        return {"error": "missing_target", "message": message}, EXIT_ERROR
    if isinstance(exc, StoreError):
        if message.startswith("ambiguous record type"):
            return {"error": "ambiguous_type", "message": message}, EXIT_VALIDATION
        if message.startswith("unknown record type"):
            return {"error": "unknown_type", "message": message}, EXIT_VALIDATION
        if message.startswith("unsafe record type"):
            return {"error": "invalid_type", "message": message}, EXIT_VALIDATION
        if message.startswith("unknown record"):
            return {"error": "not_found", "message": message}, EXIT_ERROR
        if message.startswith("record ") and "', not " in message:
            actual = message.split(" is '", 1)[1].split("', not ", 1)[0]
            return {"error": "wrong_type", "message": message, "actual_type": actual}, EXIT_ERROR
        return {"error": "store", "message": message}, EXIT_ERROR
    return {"error": "internal", "message": f"{type(exc).__name__}: {exc}"}, EXIT_ERROR


def _binding_file_present(root: Path) -> bool:
    artifacts = root / ".canon"
    return (artifacts / "store-binding.local.json").exists() or (
        artifacts / "store-binding.json"
    ).exists()


def _command_project(
    args: CanonArgs, *, read_only: bool = False, allow_missing_replica: bool = False
) -> Project:
    from orchestra.canon.project import open_store
    from orchestra.canon.workspace import Access, Workspace

    root = _required(args.root)
    if args.store:
        return open_store(
            root,
            store=args.store,
            read_only=read_only,
            allow_missing_replica=allow_missing_replica,
        )
    access = Access.READ if read_only else Access.WRITE
    if args.root_given:
        return Workspace(root=Path(root), access=access).open()
    return Workspace.resolve(
        Path(root), access=access, allow_missing_replica=allow_missing_replica
    ).open()


class _MissingTarget(OrchestraError):
    pass


def _target(args: CanonArgs, project: Project) -> Record:
    if args.id:
        return project.get(args.id, args.type)
    if not args.type or not args.subject:
        raise _MissingTarget("provide --id, or both --type and --subject")
    return project.resolve(args.type, args.subject)


def cmd_init(args: CanonArgs) -> int:
    from orchestra.canon.backend import open_backend
    from orchestra.canon.git_backend import GitContextError, assert_git_context
    from orchestra.canon.project import StoreBindingError, open_store
    from orchestra.canon.sync import init_store

    root = Path(_required(args.root))
    try:
        assert_git_context(root)
    except GitContextError as exc:
        _emit_json({"error": "git_context", "message": str(exc)})
        return EXIT_ERROR
    if args.store:
        store_path = Path(args.store)
    else:
        try:
            store_path = open_store(root).store_path
        except StoreBindingError:
            if _binding_file_present(root):
                raise
            store_path = root / ".canon"
    namespaces = [ns.strip() for ns in (args.schemas or "").split(",") if ns.strip()]
    result = init_store(open_backend(store_path), namespaces)
    _emit_json(result)
    return EXIT_OK


def _load_content_file(path: Path | None) -> bytes | None:
    from orchestra.canon.errors import StoreError

    if path is None:
        return None
    try:
        return path.read_bytes()
    except OSError as exc:
        raise StoreError(f"cannot read content file {path}: {exc}") from exc


def cmd_create(args: CanonArgs) -> int:
    project = _command_project(args)
    _, body = _resolve_body(args)
    stored = project.create(
        record_type=_required(args.type),
        subject=_required(args.subject),
        payload=_load_payload_args(args),
        body=body,
        content=_load_content_file(args.content_file),
    )
    _emit_json({"ok": True, "op": "create", "record": stored, "store": str(project.store_path)})
    return EXIT_OK


def cmd_update(args: CanonArgs) -> int:
    project = _command_project(args)
    old = _target(args, project)
    given, body = _resolve_body(args)
    stored = project.update(
        old["id"],
        record_type=old["record_type"],
        transition=args.transition,
        payload=_load_payload_args(args),
        body=body if given else None,
        expected_revision=args.expected_revision,
    )
    _emit_json({"ok": True, "op": "update", "record": stored, "store": str(project.store_path)})
    return EXIT_OK


def cmd_supersede(args: CanonArgs) -> int:
    project = _command_project(args)
    old = _target(args, project)
    given, body = _resolve_body(args)
    result = project.supersede(
        old["id"],
        record_type=old["record_type"],
        payload=_load_payload_args(args),
        body=body if given else None,
        expected_revision=args.expected_revision,
        content=_load_content_file(args.content_file),
    )
    _emit_json({**result, "store": str(project.store_path)})
    return EXIT_OK


def cmd_correct(args: CanonArgs) -> int:
    project = _command_project(args)
    old = _target(args, project)
    given, body = _resolve_body(args)
    result = project.correct(
        old["id"],
        record_type=old["record_type"],
        payload=_load_payload_args(args),
        body=body if given else None,
        subject=args.subject,
        expected_revision=args.expected_revision,
    )
    _emit_json({**result, "store": str(project.store_path)})
    return EXIT_OK


def cmd_get(args: CanonArgs) -> int:
    from orchestra.canon.errors import StoreError
    from orchestra.canon.validation import content_references

    project = _command_project(args, read_only=args.content_field is not None)
    if args.content_field is not None:
        owner = project.get(_required(args.id), args.type)
        type_def = project.schemas().get(owner["record_type"])
        digest = content_references(type_def, owner).get(args.content_field)
        if digest is None:
            raise StoreError(f"{owner['id']}: no content reference in {args.content_field!r}")
        sys.stdout.buffer.write(project.read_content(digest))
        return EXIT_OK
    record = project.get_with_write_order(_required(args.id), args.type)
    if args.body_only:
        print(record.get("body") or "")
    elif args.field:
        value: object = record
        for part in args.field.split("."):
            mapping = _as_mapping(value)
            if mapping is None or part not in mapping:
                _emit_json({"error": "field_not_found", "field": args.field})
                return EXIT_ERROR
            value = mapping[part]
        _emit_json(value)
    else:
        _emit_json(record)
    return EXIT_OK


def cmd_list(args: CanonArgs) -> int:
    from orchestra.canon.query import (
        QueryError,
        compile_grep,
        list_query,
        order_by_path,
        order_by_recorded_at,
        parse_where,
        record_matches,
        summarize,
    )

    project = _command_project(args)
    try:
        where_filters = parse_where(args.where)
        grep = compile_grep(args.grep)
    except QueryError as exc:
        _emit_json({"error": "invalid_query", "message": str(exc)})
        return EXIT_ERROR
    query, where_filters = list_query(args.type, args.state, where_filters)
    records = project.select_for_list(query)
    matched = [
        record
        for record in records
        if record_matches(
            record,
            where_filters=where_filters,
            subject=args.subject,
            exact_subject=args.exact_subject,
            grep=grep,
            since=args.since,
            until=args.until,
            has_inbound_types=args.has_inbound,
        )
    ]
    reverse = bool(args.desc)
    if args.order_by == "recorded_at":
        matched = order_by_recorded_at(matched, reverse=reverse)
    elif args.order_by:
        try:
            matched = order_by_path(matched, args.order_by, reverse=reverse)
        except TypeError as exc:
            _emit_json(
                {"error": "invalid_query", "message": f"cannot order by {args.order_by!r}: {exc}"}
            )
            return EXIT_ERROR
    if args.limit is not None:
        if args.limit < 1:
            _emit_json({"error": "invalid_query", "message": "--limit must be >= 1"})
            return EXIT_ERROR
        matched = matched[: args.limit]
    out_records = matched if args.full else [summarize(record, grep=grep) for record in matched]
    if args.fields:
        fields = [field.strip() for field in args.fields.split(",") if field.strip()]
        projected: list[dict[str, object]] = []
        for record in out_records:
            item: dict[str, object] = {}
            for field in fields:
                value: object = record
                for part in field.split("."):
                    mapping = _as_mapping(value)
                    if mapping is None or part not in mapping:
                        value = None
                        break
                    value = mapping[part]
                item[field] = value
            projected.append(item)
        out_records = projected
    if args.format == "ndjson":
        for record in out_records:
            print(json.dumps(record))
    elif args.format == "table":
        _emit_table(out_records, fields=args.fields)
    elif args.format == "tsv":
        _emit_tsv(out_records, fields=args.fields)
    else:
        _emit_json({"records": out_records, "count": len(matched)})
    return EXIT_OK


def cmd_apply(args: CanonArgs) -> int:
    """Run create, update, supersede, and correct ops from NDJSON.

    Failure semantics are continue-and-report: one bad line does not abort
    the lines around it, and the aggregate result says which lines failed.
    """
    input_arg = args.file or args.input or "-"
    text = sys.stdin.read() if input_arg == "-" else Path(input_arg).read_text()
    operations: list[JsonValue] = []
    op_lines: list[int] = []
    slots: list[dict[str, object] | None] = []
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        try:
            op = json.loads(line)
        except json.JSONDecodeError as exc:
            slots.append({"ok": False, "line": line_no, "error": "json", "message": str(exc)})
            continue
        operations.append(op)
        op_lines.append(line_no)
        slots.append(None)
    project = _command_project(args)
    applied = project.apply(operations)
    applied_results = iter(applied)
    results: list[dict[str, object]] = []
    op_index = 0
    for slot in slots:
        if slot is not None:
            results.append(slot)
            continue
        result: dict[str, object] = dict(next(applied_results))
        result["line"] = op_lines[op_index]
        op_index += 1
        results.append(result)
    failed = sum(1 for result in results if not result.get("ok"))
    _emit_json(
        {
            "ok": failed == 0,
            "op": "apply",
            "applied": len(results) - failed,
            "failed": failed,
            "results": results,
            "store": str(project.store_path),
        }
    )
    return EXIT_OK if failed == 0 else EXIT_ERROR


def cmd_validate(args: CanonArgs) -> int:
    project = _command_project(args, read_only=_is_read_only(args))
    errors = project.validate()
    count = len(project.records()) if not errors else None
    if args.format == "text":
        if errors:
            for error in errors:
                print(error)
        else:
            print(f"valid: {count} records")
    else:
        status = "invalid" if errors else "valid"
        payload: dict[str, object] = {"status": status, "errors": errors}
        if not errors:
            payload["records"] = count
        _emit_json(payload)
    return EXIT_VALIDATION if errors else EXIT_OK


def cmd_backup(args: CanonArgs) -> int:
    from orchestra.canon.backend import open_backend

    project = _command_project(args)
    backend = open_backend(project.store_path)
    path = backend.backup(args.keep)
    _emit_json({"backup": str(path)})
    return EXIT_OK


def cmd_sync(args: CanonArgs) -> int:
    from orchestra.canon.backend import open_backend
    from orchestra.canon.job import refuse_job_write
    from orchestra.canon.turso_backend import allow_migration

    refuse_job_write(Path(args.store or _required(args.root)))
    with allow_migration() if args.migrate else contextlib.nullcontext():
        project = _command_project(args, allow_missing_replica=True)
        synced = open_backend(project.store_path).sync()
    _emit_json({"ok": True, "synced": synced, "store": str(project.store_path)})
    return EXIT_OK


def cmd_export(args: CanonArgs) -> int:
    import tempfile

    from orchestra.canon.backend import open_backend
    from orchestra.canon.transfer import export_ops

    backend = open_backend(_command_project(args).store_path)
    destination = Path(_required(args.out))
    fd, tmp_name = tempfile.mkstemp(prefix=".canon-export-", dir=destination.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as out:
            count = export_ops(backend, out)
        os.replace(tmp_name, destination)
    except BaseException:
        # nosemgrep: orchestra.fail-loud-suppress -- a failed temp file cleanup must not hide the export error
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise
    _emit_json({"ops": count})
    return EXIT_OK


def cmd_import(args: CanonArgs) -> int:
    from orchestra.canon.backend import open_backend
    from orchestra.canon.transfer import import_ops

    backend = open_backend(_command_project(args).store_path)
    with Path(_required(args.source)).open(encoding="utf-8", newline="\n") as src:
        count = import_ops(backend, src)
    _emit_json({"ops": count})
    return EXIT_OK


def cmd_schemas_sync(args: CanonArgs) -> int:
    from orchestra.canon.backend import open_backend
    from orchestra.canon.sync import sync_store

    project = _command_project(args)
    result = sync_store(open_backend(project.store_path))
    _emit_json(result)
    return EXIT_VALIDATION if result["errors"] else EXIT_OK


def cmd_schemas_add(args: CanonArgs) -> int:
    from orchestra.canon.backend import open_backend
    from orchestra.canon.sync import add_namespace

    project = _command_project(args)
    result = add_namespace(open_backend(project.store_path), _required(args.namespace))
    _emit_json(result)
    return EXIT_VALIDATION if result["errors"] else EXIT_OK


def cmd_merge(args: CanonArgs) -> int:
    from orchestra.canon.backend import open_backend
    from orchestra.canon.merge import (
        MergeError,
        merge_store,
        parse_namespace_map,
        parse_subject_renames,
    )
    from orchestra.canon.types import get_list, get_object, get_string

    project = _command_project(args)
    try:
        summary = merge_store(
            open_backend(project.store_path),
            project.schemas(),
            _required(args.source),
            namespaces=parse_namespace_map(args.namespace_map),
            subject_renames=parse_subject_renames(args.rename_subject),
        )
    except MergeError as exc:
        _emit_json({"error": "merge", "message": str(exc), **exc.details})
        return EXIT_ERROR
    if args.format == "json":
        _emit_json(summary)
    else:
        print("\t".join(["type", "records", "history", "log"]))
        counts = get_object(summary, "types")
        renamed_subjects = get_list(summary, "renamed_subjects")
        errors = get_list(summary, "errors")
        if counts is None:
            raise KeyError("types")
        if renamed_subjects is None:
            raise KeyError("renamed_subjects")
        if errors is None:
            raise KeyError("errors")
        for record_type in counts:
            row = get_object(counts, record_type)
            if row is None:
                raise KeyError(record_type)
            print(
                "\t".join([record_type, str(row["records"]), str(row["history"]), str(row["log"])])
            )
        for raw_item in renamed_subjects:
            item = raw_item if isinstance(raw_item, dict) else None
            if item is None:
                raise TypeError("renamed subject must be an object")
            record_type = get_string(item, "record_type")
            old = get_string(item, "old")
            new = get_string(item, "new")
            if record_type is None or old is None or new is None:
                raise KeyError("renamed subject fields")
            print(f"renamed {record_type} {old} -> {new}")
        print(f"validation: {summary['status']}")
        for error in errors:
            print(error)
    errors = get_list(summary, "errors")
    if errors is None:
        raise KeyError("errors")
    return EXIT_VALIDATION if errors else EXIT_OK


def _type_summary(type_def: TypeDef) -> object:
    summary: dict[str, object] = {
        "record_type": type_def.record_type,
        "purpose": type_def.purpose,
        "lifecycle": type_def.lifecycle.name,
        "initial": type_def.lifecycle.initial,
        "transitions": {k: list(v) for k, v in type_def.lifecycle.transitions.items()},
        "fields": type_def.fields,
        "sections": list(type_def.sections),
    }
    if type_def.retired:
        summary["retired"] = True
    return summary


def _module_summaries(modules: Mapping[str, JsonObject]) -> dict[str, object]:
    from orchestra.canon.types import get_list, get_object

    summaries: dict[str, object] = {}
    for namespace, module in modules.items():
        version = module["version"]
        module_types = get_object(module, "types")
        if module_types is None:
            raise KeyError("types")
        retired_names = get_list(module, "retired_types") or []
        retired = {name for name in retired_names if isinstance(name, str)}
        type_summaries: dict[str, object] = {}
        for name in module_types:
            spec = get_object(module_types, name)
            if spec is None:
                raise KeyError(name)
            summary: dict[str, object] = {
                "purpose": spec["purpose"],
                "lifecycle": spec["lifecycle"],
            }
            if name in retired:
                summary["retired"] = True
            type_summaries[name] = summary
        summaries[namespace] = {"version": version, "types": type_summaries}
    return summaries


def _no_store_here(error: StoreNotReady) -> bool:
    from orchestra.canon.project import NoArtifactStoreError

    return error.cause is None or isinstance(error.cause, NoArtifactStoreError)


def cmd_schemas_show(args: CanonArgs) -> int:
    from orchestra.canon.modules import discover
    from orchestra.canon.schema import SchemaError
    from orchestra.canon.workspace import StoreNotReady

    try:
        schemas = _command_project(args).schemas()
    except StoreNotReady as exc:
        if args.store or args.type or not _no_store_here(exc):
            raise
        installed = {name: found.module for name, found in discover().items()}
        if args.namespace:
            if args.namespace not in installed:
                raise SchemaError(f"namespace {args.namespace!r} is not installed") from None
            _emit_json(installed[args.namespace])
        else:
            _emit_json({"schemas": _module_summaries(installed)})
        return EXIT_OK
    if args.type:
        _emit_json(_type_summary(schemas.get(schemas.resolve_type(args.type))))
        return EXIT_OK
    if args.namespace:
        if args.namespace not in schemas.modules:
            raise SchemaError(f"namespace {args.namespace!r} is not in this store")
        _emit_json(schemas.modules[args.namespace])
        return EXIT_OK
    _emit_json({"schemas": _module_summaries(schemas.modules)})
    return EXIT_OK


def _add_payload_args(p: argparse.ArgumentParser, what: str = "payload") -> None:
    p.add_argument("--payload", help=f"JSON {what} object")
    p.add_argument("--payload-file", help=f"Read JSON {what} from file ('-' for stdin)")
    p.add_argument(
        "-p",
        "--set",
        action="append",
        default=[],
        dest="set_values",
        metavar="key=value",
        help="Set one payload field; the value is JSON-decoded when possible (repeatable)",
    )


def _add_body_args(p: argparse.ArgumentParser, help_text: str) -> None:
    p.add_argument("--body", help=help_text)
    p.add_argument("--body-file", help="Read Markdown body from file ('-' for stdin)")


def _add_target_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--type", help="Qualified or short record type")
    p.add_argument("--id", help="Record id")
    p.add_argument(
        "--subject", help="With --type and no --id, target the latest record with this subject"
    )


def _add_revision_arg(p: argparse.ArgumentParser, default: str | None) -> None:
    p.add_argument(
        "--expected-revision",
        default=default,
        help="Exact revision string, or '@current' to re-read and use whatever is current",
    )


def _configure_init(p_init: argparse.ArgumentParser) -> None:
    p_init.add_argument(
        "--schemas",
        help="Comma-separated namespaces of installed schema modules, e.g. score,conductor,tuner",
    )
    p_init.set_defaults(func=cmd_init)


def _configure_create(p_create: argparse.ArgumentParser) -> None:
    p_create.add_argument("--type", required=True, help="Qualified or short record type")
    p_create.add_argument("--subject", required=True, help="Record subject")
    _add_payload_args(p_create)
    _add_body_args(p_create, "Markdown body text")
    p_create.add_argument(
        "--content-file", type=Path, help="File matching a payload content digest"
    )
    p_create.set_defaults(func=cmd_create)


def _configure_update(p_update: argparse.ArgumentParser) -> None:
    _add_target_args(p_update)
    p_update.add_argument(
        "--transition",
        help="Target lifecycle state; omit to patch payload/body in place",
    )
    _add_revision_arg(p_update, _CURRENT_REVISION)
    _add_payload_args(p_update, "payload updates")
    _add_body_args(p_update, "Markdown body text (replaces the current body)")
    p_update.set_defaults(func=cmd_update)


def _configure_supersede(p_sup: argparse.ArgumentParser) -> None:
    _add_target_args(p_sup)
    _add_revision_arg(p_sup, _CURRENT_REVISION)
    _add_payload_args(p_sup, "payload for the successor")
    _add_body_args(p_sup, "Markdown body for the successor (default: the predecessor's body)")
    p_sup.add_argument("--content-file", type=Path, help="File matching a payload content digest")
    p_sup.set_defaults(func=cmd_supersede)


def _configure_correct(p_correct: argparse.ArgumentParser) -> None:
    _add_target_args(p_correct)
    _add_revision_arg(p_correct, None)
    _add_payload_args(p_correct, "payload overrides for the successor")
    _add_body_args(p_correct, "Markdown body for the successor (default: the original's body)")
    p_correct.set_defaults(func=cmd_correct)


def _configure_apply(p_apply: argparse.ArgumentParser) -> None:
    p_apply.epilog = "Create and supersede accept content_base64 for schema-declared content."
    p_apply.add_argument(
        "input",
        nargs="?",
        default="-",
        help="NDJSON file of {op, type, id, ...} operations, or '-' for stdin (default '-')",
    )
    p_apply.add_argument("--file", help="NDJSON input path (alias for positional input)")
    p_apply.set_defaults(func=cmd_apply)


def _configure_get(p_get: argparse.ArgumentParser) -> None:
    p_get.add_argument("--type", help="Qualified or short record type; narrows a wrong-type error")
    p_get.add_argument("--id", required=True)
    get_shape = p_get.add_mutually_exclusive_group()
    get_shape.add_argument("--field", help="Emit one dot-separated field from the record")
    get_shape.add_argument("--body-only", action="store_true", help="Emit only the Markdown body")
    get_shape.add_argument("--content-field", help="Emit verified file bytes for a payload field")
    p_get.set_defaults(func=cmd_get)


def _configure_list(p_list: argparse.ArgumentParser) -> None:
    p_list.add_argument("--type")
    p_list.add_argument("--state")
    p_list.add_argument(
        "--where",
        action="append",
        default=[],
        metavar="payload.<field>=<value>",
        help=(
            "Filter by payload.<field> or derived.<field> (repeatable; AND). "
            "Supports =, !=, and =any_of:a,b,c. Nested paths (payload.a.b) walk "
            "dicts. derived fields (e.g. derived.ready) are computed at read time. "
            "Values are JSON-decoded when possible."
        ),
    )
    p_list.add_argument(
        "--subject",
        help="Match records whose subject equals this value, or starts with it (exact-or-prefix)",
    )
    p_list.add_argument(
        "--exact-subject", action="store_true", help="Make --subject an exact-only match"
    )
    p_list.add_argument(
        "--grep",
        help="Case-insensitive regex match against the record body (not frontmatter fields)",
    )
    p_list.add_argument(
        "--full",
        action="store_true",
        help="Emit full records (including body) instead of the default compact summary",
    )
    p_list.add_argument("--since", help="Only records with recorded_at >= this ISO-8601 timestamp")
    p_list.add_argument("--until", help="Only records with recorded_at <= this ISO-8601 timestamp")
    p_list.add_argument(
        "--has-inbound",
        action="append",
        default=[],
        dest="has_inbound",
        metavar="<relationship_type>",
        help=(
            "Only records with at least one inbound relationship of this type "
            "(derived.referenced_by; repeatable, AND semantics)"
        ),
    )
    p_list.add_argument(
        "--order-by",
        dest="order_by",
        metavar="FIELD",
        help=(
            "Sort matched records by recorded_at, subject, lifecycle_state, "
            "or a dotted payload.<field>/derived.<field> path "
            "(oldest/ascending first; missing values sort first)"
        ),
    )
    p_list.add_argument("--desc", action="store_true", help="Reverse the active --order-by sort")
    p_list.add_argument(
        "--limit",
        type=int,
        default=None,
        metavar="N",
        help="Return at most N matched records after filter and sort",
    )
    p_list.add_argument("--fields", help="Comma-separated fields to emit (dot paths supported)")
    p_list.add_argument("--format", choices=["json", "ndjson", "table", "tsv"], default="json")
    p_list.set_defaults(func=cmd_list)


def _configure_validate(p_validate: argparse.ArgumentParser) -> None:
    p_validate.add_argument(
        "--format",
        choices=["json", "text"],
        default="json",
        help="json prints {status, errors}; text prints one error per line",
    )
    p_validate.set_defaults(func=cmd_validate)


def _configure_backup(p_backup: argparse.ArgumentParser) -> None:
    p_backup.add_argument("--keep", type=int, default=14)
    p_backup.set_defaults(func=cmd_backup)


def _configure_sync(p_sync: argparse.ArgumentParser) -> None:
    p_sync.add_argument(
        "--migrate",
        action="store_true",
        help="Change the index schema of the remote store to the version of this code",
    )
    p_sync.set_defaults(func=cmd_sync)


def _configure_export(p_export: argparse.ArgumentParser) -> None:
    p_export.add_argument("--out", required=True, help="Destination JSONL file")
    p_export.add_argument("--store", default=argparse.SUPPRESS, help="Store root path")
    p_export.set_defaults(func=cmd_export)


def _configure_import(p_import: argparse.ArgumentParser) -> None:
    p_import.add_argument("source", help="Source JSONL file")
    p_import.add_argument("--store", default=argparse.SUPPRESS, help="Store root path")
    p_import.set_defaults(func=cmd_import)


def _configure_schemas(p_schemas: argparse.ArgumentParser) -> None:
    schemas_sub = p_schemas.add_subparsers(dest="schemas_command", required=True)
    p_sync = schemas_sub.add_parser(
        "sync", help="Copy installed modules into the store, run migrations, then validate"
    )
    p_sync.set_defaults(func=cmd_schemas_sync)
    p_add = schemas_sub.add_parser("add", help="Add an installed module to the store and sync it")
    p_add.add_argument("namespace")
    p_add.set_defaults(func=cmd_schemas_add)
    p_show = schemas_sub.add_parser(
        "show", help="Show the module snapshots a store validates against"
    )
    p_show.add_argument("namespace", nargs="?", help="Print this namespace's full module")
    p_show.add_argument("--type", help="Print one type: purpose, lifecycle, transitions, fields")
    p_show.set_defaults(func=cmd_schemas_show)


def _configure_merge(p_merge: argparse.ArgumentParser) -> None:
    p_merge.add_argument("source", help="Source store directory (a .canon-style directory)")
    p_merge.add_argument(
        "--namespace",
        action="append",
        default=[],
        dest="namespace_map",
        metavar="OLD=NEW",
        help="Rename a source namespace",
    )
    p_merge.add_argument(
        "--rename-subject",
        action="append",
        default=[],
        metavar="NS:TYPE:OLD=NEW",
        help="Rename a subject, and the references to it, while merging",
    )
    p_merge.add_argument("--format", choices=["table", "json"], default="table")
    p_merge.set_defaults(func=cmd_merge)


_COMMANDS: dict[str, tuple[str, Callable[[argparse.ArgumentParser], None]]] = {
    "init": ("Initialize a store (requires git context)", _configure_init),
    "create": ("Create a new record", _configure_create),
    "update": ("Transition or patch an existing record", _configure_update),
    "supersede": ("Supersede with a new record id", _configure_supersede),
    "correct": (
        "Append a correcting successor to an event record; the original stays",
        _configure_correct,
    ),
    "apply": ("Run many create/update/supersede/correct ops from NDJSON", _configure_apply),
    "get": ("Fetch one record", _configure_get),
    "list": ("List records", _configure_list),
    "validate": ("Validate every record and reference in the store", _configure_validate),
    "backup": ("Back up a SQLite store", _configure_backup),
    "sync": ("Sync a remote-backed store", _configure_sync),
    "export": ("Export deterministic operation JSONL", _configure_export),
    "import": ("Import operation JSONL into an empty SQLite store", _configure_import),
    "schemas": ("Manage the schema modules of a store", _configure_schemas),
    "merge": ("Merge every record of another store into this one", _configure_merge),
}


def _add_global_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--root", default=None, help="Project root (default: cwd)")
    parser.add_argument("--store", default=None, help="Store root path")
    parser.add_argument(
        "--read-only",
        action="store_true",
        dest="read_only",
        help="Refuse every mutating command (init/create/update/supersede/correct/apply/"
        "schemas sync/schemas add); reads still work (default: $CANON_READONLY=1)",
    )


class _CommandProbe(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise argparse.ArgumentError(None, message)


class _Selection(argparse.Namespace):
    help: bool
    remaining: list[str]


def _selected_command(argv: list[str]) -> str | None:
    probe = _CommandProbe(add_help=False)
    _add_global_options(probe)
    probe.add_argument("-h", "--help", action="store_true")
    probe.add_argument("remaining", nargs=argparse.REMAINDER)
    try:
        selection, _ = probe.parse_known_args(argv, namespace=_Selection())
    # nosemgrep: orchestra.fail-loud-except -- a probe only; the full parser reports the argument error
    except argparse.ArgumentError:
        return None
    if selection.help or not selection.remaining:
        return None
    candidate = selection.remaining[0]
    return candidate if candidate in _COMMANDS else None


def build_parser(*, selected: str | None = None) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="canon", description="Git-backed typed record store")
    _add_global_options(parser)
    # Keep the full command list in root usage, including on argument errors.
    metavar = "{" + ",".join(_COMMANDS) + "}" if selected else None
    sub = parser.add_subparsers(dest="command", required=True, metavar=metavar)
    for name, (help_text, configure) in _COMMANDS.items():
        if selected is None or name == selected:
            configure(sub.add_parser(name, help=help_text))
    return parser


def _dispatch(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    parser = build_parser(selected=_selected_command(argv))
    args = parser.parse_args(argv, namespace=CanonArgs())
    args.root_given = bool(args.root)
    args.root = Path(args.root).resolve() if args.root else Path.cwd()
    if _refuses_write(args) and _is_read_only(args):
        _emit_json(
            {
                "error": "read_only",
                "message": f"{args.command!r} is disabled: runtime is in read-only mode",
            }
        )
        return EXIT_ERROR
    if args.func is None:
        raise RuntimeError("command handler was not configured")
    return args.func(args)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point (console script, ``python -m orchestra.canon``)."""
    try:
        return _dispatch(argv)
    except json.JSONDecodeError as exc:
        _emit_json({"error": "json", "message": str(exc)})
        return EXIT_ERROR
    except _BodyArgError as exc:
        _emit_json({"error": "invalid_body", "message": str(exc)})
        return EXIT_ERROR
    except Exception as exc:  # noqa: BLE001 -- the CLI reports every error as its JSON reply
        payload, code = _error_response(exc)
        _emit_json(payload)
        return code


if __name__ == "__main__":
    raise SystemExit(main())
