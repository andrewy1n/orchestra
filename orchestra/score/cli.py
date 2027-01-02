"""CLI wiring for Score planning commands."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from orchestra.tools.command_kit import Command, CommandError, emit_json

if TYPE_CHECKING:
    from orchestra.score.planning import autonomy


def _configure_autonomy(set_autonomy: argparse.ArgumentParser) -> None:
    set_autonomy.add_argument("effort", nargs="?", help="Effort slug")
    set_autonomy.add_argument("level", nargs="?", help="gated, auto-plan, or auto-phases")
    set_autonomy.add_argument(
        "--migrate", action="store_true", help="Map autonomy constraints to levels"
    )
    set_autonomy.add_argument(
        "--apply", action="store_true", help="With --migrate, write the changes"
    )
    set_autonomy.add_argument("--json", action="store_true", help="Print one JSON object")
    set_autonomy.add_argument(
        "--cwd", default=None, help="Directory inside the repo (default: cwd)"
    )
    set_autonomy.add_argument("--store", default=None, metavar="DIR", help="Store repo root")


def _print_migration(report: autonomy.MigrationReport, *, as_json: bool) -> None:
    rows = [
        {"constraint": m.constraint, "effort": m.effort, "level": m.level} for m in report.mappings
    ]
    if as_json:
        emit_json(
            {
                "mappings": rows,
                "notes": report.notes,
                "applied": report.applied,
                "levels": report.levels,
            }
        )
        return
    for row in rows:
        print(f"{row['constraint']}: {row['effort']} -> {row['level']}")
    for note in report.notes:
        print(note)
    print("applied" if report.applied else "dry run; pass --apply to write")


def _autonomy(args: argparse.Namespace) -> int:
    from orchestra.canon.errors import StoreError
    from orchestra.canon.project import StoreBindingError
    from orchestra.canon.workspace import Access, open_for_command
    from orchestra.score.planning import autonomy

    start = Path(args.cwd).expanduser() if args.cwd else Path.cwd()
    pinned = Path(args.store).expanduser() if args.store else None
    writes = not args.migrate or args.apply
    project = open_for_command(start, Access.WRITE if writes else Access.READ, store=pinned)
    try:
        if args.migrate:
            _print_migration(
                autonomy.migrate(project, apply=bool(args.apply)), as_json=bool(args.json)
            )
            return 0
        if not args.effort or not args.level:
            raise CommandError("an effort and a level are required")
        record = autonomy.set_autonomy(project, args.effort, args.level)
    except (autonomy.AutonomyError, OSError, RuntimeError, StoreBindingError, StoreError) as exc:
        raise CommandError(str(exc)) from exc
    if args.json:
        emit_json({"effort": args.effort, "autonomy": args.level, "record": record["id"]})
    else:
        print(f"{args.effort}: autonomy {args.level}")
    return 0


def _configure_blueprint_hash(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("body_file", help="Blueprint body with a ## Contract section")
    artifacts = parser.add_mutually_exclusive_group()
    artifacts.add_argument(
        "--artifact", action="append", default=[], help="Pinned artifact path (repeatable)"
    )
    artifacts.add_argument(
        "--artifact-id", action="append", default=[], help="Exact artifact revision ID (repeatable)"
    )
    parser.add_argument("--store", metavar="DIR", help="Store repo root for artifact revisions")
    parser.add_argument(
        "--cwd", default=None, help="Directory the artifact paths start from (default: cwd)"
    )


def _blueprint_hash(args: argparse.Namespace) -> int:
    from orchestra.canon.sections import body_sections
    from orchestra.canon.workspace import Access, open_for_command
    from orchestra.score.planning.artifacts import ArtifactError, compute_blueprint_contract_sha256

    root = Path(args.cwd).expanduser() if args.cwd else Path.cwd()
    try:
        body = Path(args.body_file).expanduser().read_text(encoding="utf-8")
        contract = body_sections(body).get("Contract")
        if not contract:
            raise CommandError(f"{args.body_file} has no ## Contract section")
        project = None
        if args.artifact_id:
            store = Path(args.store).expanduser() if args.store else None
            project = open_for_command(root, Access.READ, store=store)
        print(
            compute_blueprint_contract_sha256(
                root, contract, args.artifact, artifact_pins=args.artifact_id, project=project
            )
        )
    except (OSError, ArtifactError) as exc:
        raise CommandError(str(exc)) from exc
    return 0


def _configure_scaffold(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("phase", help="Phase slug; its ## Requires is copied into Local decisions")
    parser.add_argument("--cwd", default=None, help="Directory inside the repo (default: cwd)")
    parser.add_argument("--store", default=None, metavar="DIR", help="Store repo root")
    parser.add_argument(
        "--full-replan", action="store_true", help="Use the latest supported blueprint version"
    )


def _scaffold(args: argparse.Namespace) -> int:
    from orchestra.canon.payload_view import payload_field
    from orchestra.canon.sections import body_section
    from orchestra.canon.workspace import Access, open_for_command
    from orchestra.score.lookups import current_phase
    from orchestra.score.planning.blueprint import current_blueprint_record
    from orchestra.score.planning.templates import (
        blueprint_scaffold,
        latest_template_version,
        supported_template_version,
    )

    start = Path(args.cwd).expanduser() if args.cwd else Path.cwd()
    pinned = Path(args.store).expanduser() if args.store else None
    project = open_for_command(start, Access.READ, store=pinned)
    records = project.records()
    record = current_phase(args.phase, records)
    if record is None:
        raise CommandError(f"no score:phase with subject {args.phase!r}")
    requires = body_section(record.get("body") or "", "Requires")
    existing = current_blueprint_record(records, args.phase)
    version = latest_template_version()
    if existing is not None and not args.full_replan:
        existing_version = supported_template_version(payload_field(existing, "template_version"))
        if existing_version is None:
            raise CommandError("active blueprint template_version is missing or unknown")
        version = existing_version
    print(blueprint_scaffold(requires=requires, version=version), end="")
    return 0


def _configure_check_outline(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("phase", help="Phase slug")
    parser.add_argument("--cwd", default=None, help="Directory inside the repo (default: cwd)")
    parser.add_argument("--store", default=None, metavar="DIR", help="Store repo root")


def _check_outline(args: argparse.Namespace) -> int:
    from orchestra.canon.errors import StoreError
    from orchestra.canon.workspace import Access, open_for_command
    from orchestra.score.planning.phase_contract import outline_problems
    from orchestra.score.planning.phase_shape import shape_warnings

    start = Path(args.cwd).expanduser() if args.cwd else Path.cwd()
    pinned = Path(args.store).expanduser() if args.store else None
    project = open_for_command(start, Access.READ, store=pinned)
    try:
        records = project.records()
        problems = outline_problems(args.phase, records)
        warnings = shape_warnings(records, args.phase)
    except StoreError as exc:
        raise CommandError(str(exc)) from exc
    for problem in problems:
        print(problem, file=sys.stderr)
    for warning in warnings:
        print(f"warning: {warning.id}: {warning.message}", file=sys.stderr)
    return 1 if problems else 0


def _configure_cutover(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--cwd", default=None, help="Directory inside the repo (default: cwd)")
    parser.add_argument("--store", default=None, metavar="DIR", help="Store repo root")


def _configure_artifact_migration(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--apply", action="store_true", help="Write verified mappings after a backup"
    )
    parser.add_argument(
        "--accept-unrecoverable",
        action="append",
        default=[],
        metavar="BLUEPRINT-ID",
        help=(
            "Leave this superseded, unreferenced blueprint unpinned when its original "
            "artifact bytes cannot be recovered; repeat for more"
        ),
    )
    parser.add_argument("--json", action="store_true", help="Print one JSON object")
    parser.add_argument("--cwd", default=None, help="Directory inside the repo (default: cwd)")
    parser.add_argument("--store", default=None, metavar="DIR", help="Store repo root")


def _print_artifact_migration(report: object, *, as_json: bool) -> None:
    from orchestra.score.planning.artifact_migration import MigrationReport

    if not isinstance(report, MigrationReport):
        raise CommandError("invalid artifact migration report")
    payload = report.as_json()
    if as_json:
        emit_json(payload)
        return
    print("applied" if report.applied else "dry run; pass --apply to write")
    for path in report.tracked_paths:
        print(f"tracked planning file: {path}")
    for item in report.mappings:
        print(f"{item.contract_sha256} {item.path} {item.digest}")
    for path in report.retirement_candidates:
        print(f"retirement candidate: {path}")
    if report.planning_system_decisions:
        print(f"planning-system-decisions: {report.planning_system_decisions}")
    if report.backup:
        print(f"backup: {report.backup}")
    for label, rows in (
        ("accepted unrecoverable", report.accepted_unrecoverable),
        ("unresolved", report.unresolved),
        ("conflict", report.conflicts),
        ("mismatch", report.mismatches),
        ("missing bytes", report.missing_bytes),
    ):
        for row in rows:
            print(f"{label}: {row}")


def _migrate_artifacts(args: argparse.Namespace) -> int:
    from dataclasses import replace

    from orchestra.canon.errors import StoreError
    from orchestra.canon.validation import ValidationError
    from orchestra.canon.workspace import Access, open_for_command
    from orchestra.score.planning.artifact_migration import MigrationError, migrate_artifacts
    from orchestra.tools.artifacts import ArtifactError
    from orchestra.tools.errors import ToolError

    start = Path(args.cwd).expanduser() if args.cwd else Path.cwd()
    pinned = Path(args.store).expanduser() if args.store else None
    writes = bool(args.apply)
    project = open_for_command(start, Access.READ, store=pinned)
    try:
        report = migrate_artifacts(
            replace(project, read_only=not writes),
            apply=writes,
            accepted=frozenset(args.accept_unrecoverable),
        )
    except (ArtifactError, MigrationError, OSError, StoreError, ToolError, ValidationError) as exc:
        raise CommandError(str(exc)) from exc
    _print_artifact_migration(report, as_json=bool(args.json))
    if not report.ok:
        raise CommandError("artifact migration is unresolved", 1)
    return 0


def _cutover(args: argparse.Namespace) -> int:
    from orchestra.canon.errors import StoreError
    from orchestra.canon.validation import ValidationError
    from orchestra.canon.workspace import Access, open_for_command
    from orchestra.score.planning.template_cutover import migrate_template_v1

    start = Path(args.cwd).expanduser() if args.cwd else Path.cwd()
    pinned = Path(args.store).expanduser() if args.store else None
    project = open_for_command(start, Access.WRITE, store=pinned)
    try:
        count = migrate_template_v1(project)
    except (StoreError, ValidationError) as exc:
        raise CommandError(str(exc)) from exc
    print(f"superseded {count} planning records")
    return 0


def _configure_artifact_store(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--cwd", help="Directory inside the repo (default: cwd)")
    parser.add_argument("--store", metavar="DIR", help="Store repo root")


def _configure_artifact_links(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--idea", help="Idea subject")
    parser.add_argument("--effort", help="Effort subject")
    parser.add_argument("--phase", help="Phase subject")


def _configure_artifact_publish(parser: argparse.ArgumentParser) -> None:
    _configure_artifact_store(parser)
    _configure_artifact_links(parser)
    parser.add_argument("subject", help="Artifact subject")
    parser.add_argument("file", type=Path, help="Local artifact file")
    parser.add_argument("--title", help="Artifact title (defaults to file stem for new artifacts)")
    parser.add_argument("--format", help="Artifact format (defaults to file extension)")
    parser.add_argument("--supersede", metavar="ID", help="Current revision ID to replace")


def _configure_artifact_associate(parser: argparse.ArgumentParser) -> None:
    _configure_artifact_store(parser)
    _configure_artifact_links(parser)
    parser.add_argument("id", help="Current artifact revision ID")


def _configure_artifact_history(parser: argparse.ArgumentParser) -> None:
    _configure_artifact_store(parser)
    parser.add_argument("subject", help="Artifact subject")


def _configure_artifact_export(parser: argparse.ArgumentParser) -> None:
    _configure_artifact_store(parser)
    parser.add_argument("selector", help="Artifact subject, or a revision ID with --id")
    parser.add_argument("--id", action="store_true", help="Select an exact revision by ID")
    parser.add_argument("-o", "--output", type=Path, help="Write bytes to a file instead of stdout")


def _artifact(args: argparse.Namespace) -> int:
    from orchestra.canon.errors import StoreError
    from orchestra.canon.validation import ValidationError
    from orchestra.canon.workspace import Access, open_for_command
    from orchestra.score.planning import artifact_records

    action = args.command_path[-1]
    start = Path(args.cwd).expanduser() if args.cwd else Path.cwd()
    pinned = Path(args.store).expanduser() if args.store else None
    writes = action in {"publish", "associate"}
    try:
        project = open_for_command(start, Access.WRITE if writes else Access.READ, store=pinned)
        if action == "export":
            data = artifact_records.export(project, args.selector, by_id=args.id)
            if args.output is None:
                sys.stdout.buffer.write(data)
            else:
                args.output.expanduser().write_bytes(data)
            return 0
        if writes:
            if action == "publish":
                path: Path = args.file.expanduser()
                if not path.is_file():
                    raise StoreError(f"artifact input must be a file: {path}")
                record = artifact_records.publish(
                    project,
                    args.subject,
                    path,
                    path.read_bytes(),
                    title=args.title,
                    format_name=args.format,
                    supersedes=args.supersede,
                    idea=args.idea,
                    effort=args.effort,
                    phase=args.phase,
                )
            else:
                record = artifact_records.associate(
                    project, args.id, idea=args.idea, effort=args.effort, phase=args.phase
                )
            emit_json(artifact_records.metadata(record))
        else:
            records = (
                artifact_records.history(project, args.subject)
                if action == "history"
                else artifact_records.current_artifacts(project)
            )
            emit_json([artifact_records.metadata(record) for record in records])
    except (OSError, StoreError, ValidationError) as exc:
        raise CommandError(str(exc)) from exc
    return 0


def commands(plan_extensions: tuple[Command, ...] = ()) -> list[Command]:
    return [
        Command(
            "artifact",
            "Publish and retrieve planning artifacts",
            children=(
                Command(
                    "publish",
                    "Publish a file and print revision metadata as JSON",
                    configure=_configure_artifact_publish,
                    handle=_artifact,
                ),
                Command(
                    "associate",
                    "Add planning links in a new revision and print JSON",
                    configure=_configure_artifact_associate,
                    handle=_artifact,
                ),
                Command(
                    "list",
                    "List current artifact metadata as JSON",
                    configure=_configure_artifact_store,
                    handle=_artifact,
                ),
                Command(
                    "history",
                    "List revision metadata newest first as JSON",
                    configure=_configure_artifact_history,
                    handle=_artifact,
                ),
                Command(
                    "export",
                    "Export exact artifact bytes",
                    configure=_configure_artifact_export,
                    handle=_artifact,
                ),
            ),
        ),
        Command(
            "plan",
            "Planning templates",
            children=(
                Command(
                    "scaffold",
                    "Print the blueprint skeleton for a phase",
                    configure=_configure_scaffold,
                    handle=_scaffold,
                ),
                Command(
                    "check-outline",
                    "Check the Requires and Provides of a phase outline",
                    configure=_configure_check_outline,
                    handle=_check_outline,
                ),
                Command(
                    "migrate-template-v1",
                    "Install the current Score schema and supersede legacy plans",
                    configure=_configure_cutover,
                    handle=_cutover,
                ),
                Command(
                    "migrate-artifacts",
                    "Inventory or import historical artifact pins",
                    configure=_configure_artifact_migration,
                    handle=_migrate_artifacts,
                ),
                *plan_extensions,
            ),
        ),
        Command(
            "blueprint-hash",
            "Print the contract_sha256 of a blueprint body",
            configure=_configure_blueprint_hash,
            handle=_blueprint_hash,
        ),
        Command(
            "effort",
            "Effort settings",
            children=(
                Command(
                    "autonomy",
                    "Set an effort's autonomy level, or migrate autonomy constraints",
                    configure=_configure_autonomy,
                    handle=_autonomy,
                ),
            ),
        ),
    ]
