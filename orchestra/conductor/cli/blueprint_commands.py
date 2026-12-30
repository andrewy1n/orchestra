"""Handler for `orchestra blueprint check`."""

from __future__ import annotations

import argparse

from orchestra.conductor.cli.options import open_project, work_dir
from orchestra.tools.command_kit import Command, CommandError, emit_json


def _configure_check(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--phase", required=True, help="Phase slug")
    parser.add_argument("--json", action="store_true", help="Print one JSON object")
    parser.add_argument(
        "--cwd",
        default=None,
        help="Directory used to resolve legacy path artifacts (default: process cwd)",
    )
    parser.add_argument(
        "--store",
        default=None,
        metavar="DIR",
        help=(
            "Store repo root (default: $ORCHESTRA_STORE, then resolve from --cwd). "
            "An explicit --store or $ORCHESTRA_STORE beats $CANON_STORE"
        ),
    )


def _check(args: argparse.Namespace) -> int:
    from orchestra.canon.errors import RecordShapeError, StoreError
    from orchestra.canon.project import StoreBindingError
    from orchestra.canon.workspace import Access
    from orchestra.conductor.phases.progress.blueprint_check import (
        blueprint_notices,
        blueprint_problems,
    )
    from orchestra.conductor.phases.progress.close import CloseError
    from orchestra.config.project_config import ProjectConfigError
    from orchestra.score.lookups import current_phase
    from orchestra.score.planning.artifacts import ArtifactError

    work = work_dir(args)
    project = open_project(args, work, Access.READ)
    try:
        records = project.records()
        if current_phase(args.phase, records) is None:
            raise CommandError(f"phase {args.phase!r} not found")
        problems = blueprint_problems(records, args.phase, work, project=project)
        notices = blueprint_notices(records, args.phase, work)
    except (ArtifactError, CloseError, ProjectConfigError, RecordShapeError) as exc:
        raise CommandError(f"{args.phase}: blueprint: {exc}", 1) from exc
    except (OSError, StoreBindingError, StoreError) as exc:
        raise CommandError(f"{args.phase}: {exc}") from exc
    if args.json:
        emit_json(
            {
                "phase": args.phase,
                "ok": not problems,
                "problems": list(problems),
                "notices": list(notices),
            }
        )
    else:
        if problems:
            for problem in problems:
                print(f"{args.phase}: {problem}")
        else:
            print(f"{args.phase}: blueprint check passes")
        for notice in notices:
            print(f"{args.phase}: notice: {notice}")
    return 1 if problems else 0


def commands() -> list[Command]:
    return [
        Command(
            "blueprint",
            "Blueprint tools",
            children=(
                Command(
                    "check",
                    "Check the phase blueprint and work items against the template",
                    configure=_configure_check,
                    handle=_check,
                ),
            ),
        ),
    ]
