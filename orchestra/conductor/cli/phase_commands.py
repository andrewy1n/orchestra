"""Handlers for `orchestra gate`, `analyze`, `review-brief`, and `repair-brief`."""

from __future__ import annotations

import argparse
import json
import re
from functools import partial
from pathlib import Path
from typing import TypeGuard

from orchestra.canon.errors import RecordShapeError, StoreError
from orchestra.canon.project import StoreBindingError
from orchestra.canon.project_config import ProjectConfigError
from orchestra.canon.types import JsonValue
from orchestra.canon.workspace import Access
from orchestra.conductor.cli.options import open_project, work_dir
from orchestra.conductor.landing import gate
from orchestra.conductor.phases.progress.phase_analysis import analyze_in_store
from orchestra.conductor.verification.review.protected_paths import (
    ALWAYS_HUMAN_PATHS,
    allowed_paths,
    effective_declared_paths,
    is_broad,
)
from orchestra.conductor.verification.review.repair_brief import (
    ArchitectureContext,
    build_repair_brief,
)
from orchestra.conductor.verification.review.review_brief import build_review_brief
from orchestra.score.lookups import current_phase
from orchestra.score.planning.artifacts import ArtifactError
from orchestra.score.planning.blueprint import current_blueprint
from orchestra.score.workflow.workflow_reviews import protected_paths_approval
from orchestra.tools.command_kit import Command, CommandError, emit_json

_STORE_HELP = (
    "Store repo root (default: $ORCHESTRA_STORE, then resolve from --cwd). "
    "An explicit --store or $ORCHESTRA_STORE beats $CANON_STORE"
)


def _configure_review_brief(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--cwd",
        default=None,
        help="Worktree the diff comes from (default: process cwd)",
    )
    parser.add_argument(
        "--base",
        default="main",
        help="Diff base revision (default: main)",
    )
    parser.add_argument(
        "--phase-head",
        default="HEAD",
        help="Phase head revision (default: HEAD)",
    )
    parser.add_argument(
        "--phase",
        default=None,
        help="Include records for this phase only",
    )
    parser.add_argument("--store", default=None, metavar="DIR", help=_STORE_HELP)
    parser.add_argument(
        "--out",
        default="-",
        help="Brief path, or '-' for stdout (default)",
    )


def _configure_analyze(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("phase", help="Phase slug")
    parser.add_argument(
        "--stage",
        choices=("spec", "design", "plan", "close"),
        default="plan",
        help="Checks to run (default: plan)",
    )
    parser.add_argument("--json", action="store_true", help="Print one JSON object")
    parser.add_argument(
        "--cwd",
        default=None,
        help="Directory the store is resolved from (default: process cwd)",
    )
    parser.add_argument("--store", default=None, metavar="DIR", help=_STORE_HELP)


def _configure_gate(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("phase", help="Phase slug")
    parser.add_argument("--json", action="store_true", help="Print one JSON object")
    parser.add_argument(
        "--cwd",
        default=None,
        help="Phase worktree whose HEAD the gate checks (default: the Landing worktree)",
    )
    parser.add_argument(
        "--store",
        default=None,
        metavar="DIR",
        help=(
            "Store repo root (default: $ORCHESTRA_STORE, then resolve from --cwd, else cwd). "
            "An explicit --store or $ORCHESTRA_STORE beats $CANON_STORE"
        ),
    )


def _analyze(args: argparse.Namespace) -> int:
    start = work_dir(args)
    project = open_project(args, start, Access.READ)
    try:
        report = analyze_in_store(project, project.project_root, args.phase, args.stage)
    except (OSError, RuntimeError, StoreBindingError, StoreError, ProjectConfigError) as exc:
        raise CommandError(f"{args.phase}: {exc}") from exc
    if report is None:
        raise CommandError(f"phase {args.phase!r} not found")
    if args.json:
        emit_json(
            {
                "phase": report.phase,
                "stage": report.stage,
                "skipped": False,
                "findings": [f.to_dict() for f in report.findings],
            }
        )
    else:
        for f in report.findings:
            print(f"{f.severity} {f.code} {f.subject}: {f.message}")
        errors = sum(f.severity == "error" for f in report.findings)
        warnings = len(report.findings) - errors
        print(f"{args.phase} ({args.stage}): {errors} errors, {warnings} warnings")
    return 0 if report.ok else 1


def _gate(args: argparse.Namespace) -> int:
    head_worktree = work_dir(args).resolve() if args.cwd else None
    start = head_worktree or Path.cwd()
    project = open_project(args, start, Access.READ)
    try:
        terms = gate.gate_terms(project, args.phase, head_worktree=head_worktree)
    except (LookupError, OSError, RuntimeError, StoreBindingError, StoreError, ValueError) as exc:
        raise CommandError(f"{args.phase}: {exc}") from exc
    missing = gate.missing_terms(terms)
    if args.json:
        emit_json(
            {
                "phase": args.phase,
                "holds": not missing,
                "missing": [term.name for term in missing],
            }
        )
    elif missing:
        for line in gate.format_missing(missing):
            print(f"{args.phase}: {line}")
    else:
        print(f"{args.phase}: gate holds")
    return 1 if missing else 0


def _configure_declared_paths(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("phase", nargs="?", default=None, help="Phase slug")
    parser.add_argument(
        "--branch",
        default=None,
        help="Branch name: phase/<slug>, task/<slug>/<name> or repair/<slug>/r<n>/<lane>",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON")
    parser.add_argument(
        "--cwd",
        default=None,
        help="Directory the store is resolved from (default: process cwd)",
    )
    parser.add_argument("--store", default=None, metavar="DIR", help=_STORE_HELP)


def _phase_from_args(args: argparse.Namespace) -> str:
    if (args.phase is None) == (args.branch is None):
        raise CommandError("give exactly one of PHASE or --branch", 1)
    if args.phase is not None:
        return str(args.phase)
    match = re.fullmatch(
        r"(?:phase/([^/]+)|task/([^/]+)/[^/]+|repair/([^/]+)/r\d+/[^/]+)", args.branch
    )
    if match is None:
        raise CommandError(
            f"branch {args.branch!r} is not phase/<slug>, task/<slug>/<name> "
            "or repair/<slug>/r<n>/<lane>",
            1,
        )
    return match.group(1) or match.group(2) or match.group(3)


def _declared_paths(args: argparse.Namespace) -> int:
    phase = _phase_from_args(args)
    project = open_project(args, work_dir(args), Access.READ)
    try:
        records = project.records()
        record = current_phase(phase, records)
    except (OSError, RecordShapeError, StoreBindingError, StoreError) as exc:
        raise CommandError(f"{phase}: {exc}", 1) from exc
    if record is None:
        raise CommandError(f"phase {phase!r} not found", 1)
    blueprint = current_blueprint(records, phase)
    if blueprint is not None:
        declared = [item for item in blueprint.protected_paths if not is_broad(item)]
        approval = "current"
        reason = "the blueprint protected_paths cover the declared paths"
    else:
        declared = effective_declared_paths(str(record.get("body") or ""))
        approval_state = protected_paths_approval(records, phase)
        approval = approval_state.state
        reason = approval_state.reason
    allowed = allowed_paths(declared) if approval == "current" else []
    if args.json:
        emit_json(
            {
                "phase": phase,
                "approval": approval,
                "reason": reason,
                "declared": declared,
                "allowed": allowed,
                "always_human": sorted(ALWAYS_HUMAN_PATHS),
            }
        )
        return 0
    for pattern in allowed:
        print(pattern)
    return 0


def _write_brief(brief: str, out: str) -> int:
    if out == "-":
        print(brief, end="" if brief.endswith("\n") else "\n")
        return 0
    destination = Path(out).expanduser()
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(brief, encoding="utf-8")
    print(destination)
    return 0


def _review_brief(
    args: argparse.Namespace,
    architecture_context: ArchitectureContext,
) -> int:
    work = work_dir(args)
    project = open_project(args, work, Access.READ)
    try:
        brief = build_review_brief(
            project,
            work,
            base=args.base,
            phase_head=args.phase_head,
            phase=args.phase,
            architecture_context=architecture_context,
        )
    except (ArtifactError, RecordShapeError, OSError, RuntimeError, StoreError, ValueError) as exc:
        raise CommandError(str(exc)) from exc
    return _write_brief(brief, args.out)


def _configure_repair_brief(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--phase", required=True, help="Phase slug")
    parser.add_argument(
        "--cwd",
        default=None,
        help="Worktree path (default: process cwd)",
    )
    parser.add_argument("--store", default=None, metavar="DIR", help=_STORE_HELP)
    parser.add_argument("--lane", default=None, help="Lane name for parallel repair")
    parser.add_argument(
        "--touches",
        action="append",
        default=[],
        help="Path owned by this lane (repeatable)",
    )
    parser.add_argument(
        "--requirements",
        action="append",
        default=[],
        help="Requirement ID to scope the Locked Contract (repeatable)",
    )
    parser.add_argument(
        "--failures-file",
        default=None,
        help="Path to JSON or text failure cluster for this lane",
    )
    parser.add_argument(
        "--out",
        default="-",
        help="Brief path, or '-' for stdout (default)",
    )


def _is_object_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _arg_strings(value: object) -> tuple[str, ...]:
    if not _is_object_list(value):
        return ()
    items: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise CommandError("repeatable arguments must be strings")
        items.append(item)
    return tuple(items)


def _failure_inputs(failures_file: object) -> tuple[str | None, JsonValue | None]:
    if not isinstance(failures_file, str):
        return None, None
    path = Path(failures_file).expanduser()
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise CommandError(f"cannot read failures file {failures_file}: {exc}") from exc
    if path.suffix.lower() != ".json":
        return raw, None
    try:
        parsed: JsonValue = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise CommandError(f"invalid JSON in failures file {failures_file}: {exc}") from exc
    if isinstance(parsed, (dict, list)):
        return None, parsed
    return raw, None


def _repair_brief(args: argparse.Namespace, architecture_context: ArchitectureContext) -> int:
    work = work_dir(args)
    project = open_project(args, work, Access.READ)
    failures_text, failures_data = _failure_inputs(args.failures_file)
    try:
        brief = build_repair_brief(
            project,
            work,
            phase=args.phase,
            lane=args.lane,
            touches=_arg_strings(args.touches),
            requirements=_arg_strings(args.requirements),
            failures_text=failures_text,
            failures_data=failures_data,
            architecture_context=architecture_context,
        )
    except (
        ArtifactError,
        RecordShapeError,
        OSError,
        RuntimeError,
        StoreBindingError,
        StoreError,
        ValueError,
    ) as exc:
        raise CommandError(str(exc)) from exc
    return _write_brief(brief, args.out)


def commands(architecture_context: ArchitectureContext) -> list[Command]:
    return [
        Command(
            "declared-paths",
            "Print the protected-path patterns a phase declares, one per line",
            configure=_configure_declared_paths,
            handle=_declared_paths,
        ),
        Command(
            "review-brief",
            "Build the phase-end reviewer brief from allowed store records "
            "and git diff <base>..<phase-head>",
            configure=_configure_review_brief,
            handle=partial(
                _review_brief,
                architecture_context=architecture_context,
            ),
        ),
        Command(
            "repair-brief",
            "Build a lane repair brief from the Locked Contract, failures, and prior repair passes",
            configure=_configure_repair_brief,
            handle=partial(_repair_brief, architecture_context=architecture_context),
        ),
        Command(
            "analyze",
            "Check a phase's specification, design, work-items, and acceptances for consistency",
            configure=_configure_analyze,
            handle=_analyze,
        ),
        Command(
            "gate",
            "Check the phase gate; exit 1 and name each missing term when it does not hold",
            configure=_configure_gate,
            handle=_gate,
        ),
    ]
