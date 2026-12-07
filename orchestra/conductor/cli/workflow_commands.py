"""Parsers and handlers for `orchestra workflow`."""

from __future__ import annotations

import argparse

from orchestra.canon.errors import StoreError
from orchestra.canon.project import Project, StoreBindingError
from orchestra.canon.workspace import Access
from orchestra.conductor.briefs.render import render_skill_brief
from orchestra.conductor.cli.options import open_project, work_dir
from orchestra.conductor.phases.workflow.run_record import resolve_run
from orchestra.conductor.phases.workflow.workflow import (
    ProjectContext,
    RunAction,
    RunPreview,
    WorkflowRunError,
    next_actions,
    phase_step_action,
    preview_run,
    run_status,
)
from orchestra.score.lookups import current_phase, dependencies
from orchestra.score.workflow.workflow_reviews import Step
from orchestra.tools.command_kit import Command, CommandError, emit_json


def _add_read_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", help="Print one JSON object")
    parser.add_argument("--cwd", default=None, help="Directory used to resolve the store")
    parser.add_argument("--store", default=None, metavar="DIR", help="Store repo root")


def _configure_preview(command: argparse.ArgumentParser) -> None:
    command.add_argument("effort", help="Effort slug")
    command.add_argument("selector", help="Phase slug, ordinal, range, or comma-separated list")
    command.add_argument(
        "operation",
        choices=(
            "phase",
            "prepare",
            "deliver",
            "spec",
            "design",
            "tasks",
            "execute",
            "verify",
            "land",
        ),
        help="Built-in playbook or one workflow step",
    )
    command.add_argument("--json", action="store_true", help="Print one JSON object")
    command.add_argument("--cwd", default=None, help="Directory used to resolve the store")
    command.add_argument("--store", default=None, metavar="DIR", help="Store repo root")


def _configure_status(status: argparse.ArgumentParser) -> None:
    status.add_argument("run", help="Run subject or record id")
    _add_read_options(status)


def _configure_next(next_parser: argparse.ArgumentParser) -> None:
    next_parser.add_argument("run", help="Run subject or record id")
    next_parser.add_argument(
        "--no-brief", action="store_true", help="Omit the step brief from ready actions"
    )
    _add_read_options(next_parser)


def _configure_brief(brief: argparse.ArgumentParser) -> None:
    brief.description = (
        "Print the brief for one phase step. The brief equals the next brief for the same "
        "store state, except in a prepare run, whose barrier next applies and brief does not."
    )
    brief.add_argument("phase", nargs="?", help="Phase slug")
    brief.add_argument(
        "step",
        nargs="?",
        choices=("spec", "design", "tasks", "execute", "verify", "land"),
    )
    brief.add_argument("--skill", help="Print the brief for a skill instead of a phase step")
    scope = brief.add_mutually_exclusive_group()
    scope.add_argument(
        "--area",
        action="append",
        default=[],
        help="Product area for specification or design context",
    )
    scope.add_argument("--component", default="", help="Component for design context")
    scope.add_argument("--interface", default="", help="Interface for design context")
    _add_read_options(brief)


def _step(operation: str) -> Step | None:
    match operation:
        case "spec" | "design" | "tasks" | "execute" | "verify" | "land":
            return operation
        case _:
            return None


def _preview(project: Project, args: argparse.Namespace) -> RunPreview:
    step = _step(args.operation)
    operation = "single-step" if step is not None else args.operation
    return preview_run(project, args.effort, args.selector, operation, step=step)


def _preview_json(project: Project, preview: RunPreview) -> dict[str, object]:
    records = project.records()
    prerequisites: dict[str, list[str]] = {}
    for phase in preview.phases:
        record = current_phase(phase, records)
        if record is None:
            raise WorkflowRunError(f"phase disappeared from the store: {phase}")
        prerequisites[phase] = dependencies(record)
    return {
        "effort": preview.effort,
        "operation": preview.operation,
        "phases": list(preview.phases),
        "requested_steps": list(preview.requested_steps),
        "prerequisites": prerequisites,
        "external_dependencies": list(preview.external_dependencies),
        "snapshot_token": preview.change_token,
        "definition_version": "1",
    }


def _action_json(action: RunAction, *, with_brief: bool = True) -> dict[str, str]:
    output = {
        "phase": action.phase,
        "step": action.step,
        "state": action.state,
        "reason": action.reason,
    }
    if with_brief and action.state == "ready":
        output["brief"] = action.brief
    return output


def _open(args: argparse.Namespace, access: Access) -> Project:
    return open_project(args, work_dir(args), access)


def _preview_command(args: argparse.Namespace) -> int:
    project = _open(args, Access.READ)
    try:
        preview = _preview(project, args)
        output = _preview_json(project, preview)
    except (OSError, RuntimeError, StoreBindingError, StoreError, ValueError) as exc:
        raise CommandError(f"{args.effort}: {exc}") from exc
    if args.json:
        emit_json(output)
    else:
        print(f"{preview.operation}: {', '.join(preview.phases)}")
        print(f"steps: {', '.join(preview.requested_steps)}")
        print(f"snapshot: {preview.change_token}")
    return 0


def _status_command(args: argparse.Namespace, *, actions_only: bool) -> int:
    project = _open(args, Access.READ)
    with_brief = actions_only and not args.no_brief
    try:
        if actions_only:
            run = resolve_run(project, args.run)
            run_actions = next_actions(project, args.run)
            output: dict[str, object] = {
                "run": run,
                "actions": [_action_json(action, with_brief=with_brief) for action in run_actions],
            }
        else:
            status = run_status(project, args.run)
            run_actions = status.actions
            output = {
                "run": status.run,
                "status": "complete" if status.complete else "incomplete",
                "complete": status.complete,
                "incomplete": status.incomplete,
                "actions": [
                    _action_json(action, with_brief=with_brief) for action in status.actions
                ],
            }
    except (
        OSError,
        RuntimeError,
        StoreBindingError,
        StoreError,
        WorkflowRunError,
        ValueError,
    ) as exc:
        raise CommandError(f"{args.run}: {exc}") from exc
    if args.json:
        emit_json(output)
    else:
        print(f"{output.get('status', 'next')}: {args.run}")
        for action in run_actions:
            print(f"{action.phase} {action.step}: {action.state} {action.reason}")
    return 0


def _status(args: argparse.Namespace) -> int:
    return _status_command(args, actions_only=False)


def _next(args: argparse.Namespace) -> int:
    return _status_command(args, actions_only=True)


def _brief(args: argparse.Namespace, project_context: ProjectContext) -> int:
    if args.skill is not None:
        return _skill_brief_command(args)
    if args.phase is None or args.step is None:
        raise CommandError("arguments: give --skill or both phase and step")
    if (args.component or args.interface) and args.step != "design":
        raise CommandError("arguments: --component and --interface require the design step")
    if args.area and args.step not in ("spec", "design"):
        raise CommandError("arguments: --area requires the spec or design step")
    project = _open(args, Access.READ)
    try:
        action = phase_step_action(
            project,
            args.phase,
            args.step,
            args.area,
            project_context=project_context,
            component=args.component,
            interface=args.interface,
        )
    except (
        OSError,
        RuntimeError,
        StoreBindingError,
        StoreError,
        WorkflowRunError,
        ValueError,
    ) as exc:
        raise CommandError(f"{args.phase}: {exc}") from exc
    if action.state != "ready":
        raise CommandError(f"{args.phase}: {action.reason}")
    if args.json:
        emit_json(_action_json(action))
    else:
        print(action.brief)
    return 0


def _skill_brief_command(args: argparse.Namespace) -> int:
    if args.phase is not None or args.step is not None:
        raise CommandError("--skill: takes no phase or step")
    try:
        text = render_skill_brief(args.skill)
    except ValueError as exc:
        raise CommandError(f"{args.skill}: {exc}") from exc
    if args.json:
        emit_json({"skill": args.skill, "brief": text})
        return 0
    print(text)
    return 0


def commands(project_context: ProjectContext) -> list[Command]:
    return [
        Command(
            "workflow",
            "Preview and resume built-in workflow playbooks",
            children=(
                Command(
                    "preview",
                    "Preview a selected workflow",
                    configure=_configure_preview,
                    handle=_preview_command,
                ),
                Command(
                    "status",
                    "Show current run progress",
                    configure=_configure_status,
                    handle=_status,
                ),
                Command(
                    "next",
                    "Show safe next actions for a run",
                    configure=_configure_next,
                    handle=_next,
                ),
                Command(
                    "brief",
                    "Print the brief for one phase step",
                    configure=_configure_brief,
                    handle=lambda args: _brief(args, project_context),
                ),
            ),
        )
    ]
