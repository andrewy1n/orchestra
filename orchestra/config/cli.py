"""CLI wiring for `orchestra settings`."""

from __future__ import annotations

import argparse
from pathlib import Path

from orchestra.config.project_config import ProjectConfigError
from orchestra.config.settings import (
    SettingsStaleError,
    apply,
    describe,
    load_changes_file,
    parse_change_value,
    preview,
    providers,
    reset,
    validate,
)
from orchestra.tools.command_kit import Command, CommandError, emit_json
from orchestra.tools.errors import ToolError
from orchestra.tools.git import Git


def _configure_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--cwd", default=None, help="Directory inside the repo (default: cwd)")
    parser.add_argument("--revision", default=None, help="Git revision for the project layer")


def _configure_describe(parser: argparse.ArgumentParser) -> None:
    _configure_common(parser)


def _configure_providers(parser: argparse.ArgumentParser) -> None:
    _configure_common(parser)


def _configure_changes(parser: argparse.ArgumentParser, *, apply_write: bool) -> None:
    _configure_common(parser)
    parser.add_argument(
        "--scope",
        choices=("project", "global", "local"),
        default="project",
        help="Settings file to inspect or edit",
    )
    parser.add_argument("--changes-file", default=None, help="JSON object of dotted setting paths")
    parser.add_argument("changes", nargs="*", help="KEY=VALUE changes")
    if apply_write:
        parser.add_argument(
            "--expected-revision", required=True, help="Revision token from preview"
        )


def _configure_validate(parser: argparse.ArgumentParser) -> None:
    _configure_changes(parser, apply_write=False)


def _configure_preview(parser: argparse.ArgumentParser) -> None:
    _configure_changes(parser, apply_write=False)


def _configure_apply(parser: argparse.ArgumentParser) -> None:
    _configure_changes(parser, apply_write=True)


def _configure_reset(parser: argparse.ArgumentParser) -> None:
    _configure_common(parser)
    parser.add_argument(
        "--scope",
        choices=("project", "global", "local"),
        default="project",
        help="Settings file to edit",
    )
    parser.add_argument("--expected-revision", required=True, help="Revision token from preview")
    parser.add_argument("keys", nargs="+", help="Dotted setting names to remove")


def _worktree(args: argparse.Namespace) -> Path:
    cwd = Path(args.cwd).expanduser() if args.cwd else Path.cwd()
    try:
        return Git(cwd).root()
    except ToolError as exc:
        raise CommandError(str(exc)) from exc


def _changes(args: argparse.Namespace) -> dict[str, object]:
    found: dict[str, object] = {}
    if args.changes_file:
        found.update(load_changes_file(Path(args.changes_file).expanduser()))
    for item in args.changes:
        if "=" not in item:
            raise CommandError(f"invalid change: {item}")
        key, literal = item.split("=", 1)
        if not key:
            raise CommandError("invalid change: missing key")
        found[key] = parse_change_value(literal, key)
    return found


def _describe(args: argparse.Namespace) -> int:
    try:
        result = describe(_worktree(args), args.revision)
    except (ProjectConfigError, ToolError) as exc:
        raise CommandError(str(exc)) from exc
    emit_json(result.as_json())
    return 0


def _providers(args: argparse.Namespace) -> int:
    try:
        result = providers(_worktree(args), args.revision)
    except (ProjectConfigError, ToolError) as exc:
        raise CommandError(str(exc)) from exc
    emit_json(result.as_json())
    return 0


def _validate(args: argparse.Namespace) -> int:
    try:
        result = validate(_worktree(args), args.scope, _changes(args), args.revision)
    except (ProjectConfigError, ToolError, SettingsStaleError) as exc:
        raise CommandError(str(exc)) from exc
    emit_json(result.as_json())
    return 0


def _preview(args: argparse.Namespace) -> int:
    try:
        result = preview(_worktree(args), args.scope, _changes(args), args.revision)
    except (ProjectConfigError, ToolError, SettingsStaleError) as exc:
        raise CommandError(str(exc)) from exc
    emit_json(result.as_json())
    return 0


def _apply(args: argparse.Namespace) -> int:
    try:
        changes = _changes(args)
        if not changes:
            raise CommandError("apply requires at least one change")
        result = apply(_worktree(args), args.scope, changes, args.expected_revision, args.revision)
    except (ProjectConfigError, ToolError, SettingsStaleError) as exc:
        raise CommandError(str(exc)) from exc
    emit_json(result.as_json())
    return 0


def _reset(args: argparse.Namespace) -> int:
    try:
        for key in args.keys:
            if "=" in key:
                raise CommandError(f"reset takes setting names, not assignments: {key}")
        result = reset(
            _worktree(args), args.scope, args.keys, args.expected_revision, args.revision
        )
    except (ProjectConfigError, ToolError, SettingsStaleError) as exc:
        raise CommandError(str(exc)) from exc
    emit_json(result.as_json())
    return 0


def commands() -> list[Command]:
    return [
        Command(
            "settings",
            "Describe and edit scoped machine settings",
            children=(
                Command(
                    "describe",
                    "Print resolved settings and their origins",
                    configure=_configure_describe,
                    handle=_describe,
                ),
                Command(
                    "providers",
                    "Print discovered agent providers and model catalogs",
                    configure=_configure_providers,
                    handle=_providers,
                ),
                Command(
                    "validate",
                    "Validate candidate setting changes",
                    configure=_configure_validate,
                    handle=_validate,
                ),
                Command(
                    "preview",
                    "Preview candidate setting changes",
                    configure=_configure_preview,
                    handle=_preview,
                ),
                Command(
                    "apply",
                    "Write candidate setting changes",
                    configure=_configure_apply,
                    handle=_apply,
                ),
                Command(
                    "reset",
                    "Remove scoped setting keys",
                    configure=_configure_reset,
                    handle=_reset,
                ),
            ),
        )
    ]
