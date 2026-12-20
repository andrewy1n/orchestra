"""CLI wiring for the view commands."""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from orchestra.tools.command_kit import Command, CommandError

if TYPE_CHECKING:
    from orchestra.canon.types import Record

__all__ = ["architecture_context", "commands", "render_brief"]


def render_brief(subject: str, records: list[Record], *, root: Path | None = None) -> str:
    from orchestra.views.render import render_brief as render

    return render(subject, records, root=root)


def architecture_context(
    records: Sequence[Record], paths: Sequence[str]
) -> tuple[str, frozenset[str]]:
    from orchestra.views.architecture import render_architecture_context_with_constraints

    return render_architecture_context_with_constraints(records, paths)


def _configure_handoff(handoff: argparse.ArgumentParser) -> None:
    handoff.add_argument("--effort", default=None, help="Limit to one effort slug")


def _configure_view(view: argparse.ArgumentParser) -> None:
    view.add_argument(
        "name",
        choices=("plan", "status", "verification", "roadmap", "architecture", "stops"),
    )
    view.add_argument("--effort", default=None, help="Limit to one effort slug")
    view.add_argument(
        "--phase",
        default=None,
        help="Verification or stops: limit to one phase slug",
    )
    view.add_argument(
        "--json",
        action="store_true",
        help="Verification or stops: emit machine-readable JSON",
    )
    view.add_argument("--kind", default=None, help="Roadmap: limit ideas to one kind")
    view.add_argument("--label", default=None, help="Roadmap: limit ideas to one label")
    view.add_argument("--delivered", action="store_true", help="Roadmap: show delivered ideas")
    view.add_argument("--dismissed", action="store_true", help="Roadmap: show dismissed ideas")
    view.add_argument("--area", default=None, help="Architecture: limit to one area")
    view.add_argument("--component", default=None, help="Architecture: limit to one component")
    view.add_argument("--interface", default=None, help="Architecture: limit to one interface")
    view.add_argument(
        "--revision", default=None, help="Architecture: revision for constraint outcomes"
    )


def _configure_brief(brief: argparse.ArgumentParser) -> None:
    brief.add_argument("subject", help="Work-item subject")


def _handoff(args: argparse.Namespace) -> int:
    from orchestra.canon.errors import StoreError
    from orchestra.canon.project_config import ProjectConfigError
    from orchestra.canon.workspace import Access, open_for_command
    from orchestra.conductor.phases.progress.phase_progress import (
        PhaseProgressError,
        open_phase_progress,
    )
    from orchestra.tools.errors import ToolError
    from orchestra.views import render as views
    from orchestra.views.read.landing import require_branch_read
    from orchestra.views.read.store import ModelError, change_token, load_catalog, pinned

    project = open_for_command(Path.cwd(), Access.READ)
    try:
        catalog = load_catalog(project, change_token(project))
        with pinned(catalog):
            records = catalog.records
            text = views.render_view(
                views.VIEWS["handoff"],
                records,
                effort=args.effort,
                statuses=views.effort_statuses(records),
                progress=open_phase_progress(project, records, check_branch=require_branch_read),
                root=project.project_root,
                head_of=views.phase_head_of(records, project.project_root),
            )
    except (
        StoreError,
        views.ViewError,
        ModelError,
        ProjectConfigError,
        PhaseProgressError,
        ToolError,
    ) as exc:
        raise CommandError(str(exc), 1) from exc
    print(text)
    return 0


def _architecture(args: argparse.Namespace, root: Path, records: list[Record]) -> str:
    from orchestra.composer.architecture import SCOPE_KINDS, Scope
    from orchestra.tools.git import Git
    from orchestra.views.architecture import architecture_view, render_architecture

    given = [
        Scope(kind, name)
        for kind, name in zip(SCOPE_KINDS, (args.area, args.component, args.interface), strict=True)
        if name is not None
    ]
    if len(given) > 1:
        raise CommandError("use at most one of --area, --component, --interface", 2)
    revision = args.revision or Git(root).head()
    return render_architecture(architecture_view(records, given[0] if given else None, revision))


def _view(args: argparse.Namespace) -> int:
    from orchestra.canon.errors import StoreError
    from orchestra.canon.project_config import ProjectConfigError
    from orchestra.canon.workspace import Access, open_for_command
    from orchestra.conductor.phases.progress.phase_progress import (
        PhaseProgressError,
        open_phase_progress,
    )
    from orchestra.tools.errors import ToolError
    from orchestra.views import render as views
    from orchestra.views.read.landing import require_branch_read
    from orchestra.views.read.store import ModelError, change_token, load_catalog, pinned
    from orchestra.views.verification import (
        phase_verification_plan,
        render_verification_plan,
        verification_plan_payload,
    )

    if args.name not in {"verification", "stops"} and (args.phase is not None or args.json):
        raise CommandError(
            "--phase and --json are only supported with `view verification` or `view stops`",
            2,
        )
    if args.name == "verification" and args.json and args.phase is None:
        raise CommandError("--json requires --phase with `view verification`", 2)
    if args.name == "stops":
        return _stops(args, Path.cwd())
    project = open_for_command(Path.cwd(), Access.READ)
    try:
        catalog = load_catalog(project, change_token(project))
        with pinned(catalog):
            records = catalog.records
            if args.name == "verification" and args.phase is not None:
                plan = phase_verification_plan(
                    records,
                    project.project_root,
                    args.phase,
                    store_root=project.project_root,
                )
                if args.json:
                    print(json.dumps(verification_plan_payload(plan), indent=2))
                else:
                    print(render_verification_plan(plan))
                return 0
            if args.name == "architecture":
                print(_architecture(args, project.project_root, records))
                return 0
            text = views.render_view(
                views.VIEWS[args.name],
                views.filter_ideas(records, args.kind, args.label),
                effort=args.effort,
                statuses=None,
                progress=open_phase_progress(project, records, check_branch=require_branch_read),
                root=project.project_root,
                head_of=views.phase_head_of(records, project.project_root),
                delivered=args.delivered,
                dismissed=args.dismissed,
            )
    except (
        StoreError,
        views.ViewError,
        ModelError,
        ProjectConfigError,
        PhaseProgressError,
        ToolError,
    ) as exc:
        raise CommandError(str(exc), 1) from exc
    print(text)
    return 0


def _stops(args: argparse.Namespace, root: Path) -> int:
    from orchestra.conductor.agents.telemetry import TelemetryError
    from orchestra.tools.errors import ToolError
    from orchestra.views.read.stops import StopsViewError, owner_stops, render_stops, stops_payload

    try:
        rows = owner_stops(root, phase=args.phase)
    except (StopsViewError, TelemetryError, ToolError) as exc:
        raise CommandError(str(exc), 1) from exc
    if args.json:
        print(json.dumps(stops_payload(rows), indent=2))
    else:
        print(render_stops(rows))
    return 0


def _brief(args: argparse.Namespace) -> int:
    from orchestra.canon.errors import RecordShapeError, StoreError
    from orchestra.canon.project_config import ProjectConfigError
    from orchestra.canon.workspace import Access, open_for_command
    from orchestra.conductor.phases.progress.phase_progress import PhaseProgressError
    from orchestra.score.planning.artifacts import ArtifactError
    from orchestra.views import render as views

    project = open_for_command(Path.cwd(), Access.READ)
    try:
        text = render_brief(args.subject, views.load_records(project), root=project.project_root)
    except (
        StoreError,
        views.ViewError,
        ProjectConfigError,
        PhaseProgressError,
        ArtifactError,
        RecordShapeError,
        ValueError,
    ) as exc:
        raise CommandError(str(exc), 1) from exc
    print(text)
    return 0


def commands() -> list[Command]:
    return [
        Command(
            "handoff", "Print the handoff markdown", configure=_configure_handoff, handle=_handoff
        ),
        Command(
            "view", "Print a derived view as markdown", configure=_configure_view, handle=_view
        ),
        Command("brief", "Print one work-item's brief", configure=_configure_brief, handle=_brief),
    ]
