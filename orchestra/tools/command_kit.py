from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from textwrap import fill
from typing import Protocol

from orchestra.tools.errors import OrchestraError


class SubparserGroup(Protocol):
    def add_parser(self, name: str, *, help: str = ...) -> argparse.ArgumentParser | None: ...


@dataclass(frozen=True)
class _SelectedSubparsers(SubparserGroup):
    group: SubparserGroup
    selected: str | None
    names: set[str] = field(default_factory=set[str])

    def add_parser(self, name: str, **kwargs: str) -> argparse.ArgumentParser | None:
        self.names.add(name)
        parser = self.group.add_parser(name, **kwargs)
        return parser if name == self.selected else None

    @property
    def selects_known_command(self) -> bool:
        return self.selected in self.names


def selected_subparsers(group: SubparserGroup, argv: Sequence[str]) -> _SelectedSubparsers:
    # The root has no positional arguments before the verb and only has a help option.
    selected = next((word for word in argv if word == "-" or not word.startswith("-")), None)
    return _SelectedSubparsers(group, selected)


@dataclass(frozen=True)
class Command:
    name: str
    help: str
    configure: Callable[[argparse.ArgumentParser], None] | None = None
    handle: Callable[[argparse.Namespace], int] | None = None
    passthrough: bool = False
    children: tuple[Command, ...] = ()
    plumbing: bool = False


class CommandError(OrchestraError):
    def __init__(self, message: str, exit_code: int = 2) -> None:
        super().__init__(message)
        self.message = message
        self.exit_code = exit_code


def mount(sub: SubparserGroup, commands: Sequence[Command], parents: tuple[str, ...] = ()) -> None:
    for command in commands:
        if command.plumbing and not parents:
            parser = sub.add_parser(command.name)
        else:
            parser = sub.add_parser(command.name, help=command.help)
        if parser is None:
            continue
        if command.configure is not None:
            command.configure(parser)
        path = (*parents, command.name)
        parser.set_defaults(
            handler=command.handle, passthrough=command.passthrough, command_path=path
        )
        if command.children:
            mount(parser.add_subparsers(required=True), command.children, path)


def plumbing_help(commands: Sequence[Command]) -> str:
    lines = ["Plumbing:"]

    def add_entries(commands: Sequence[Command], parents: tuple[str, ...]) -> None:
        for command in commands:
            path = (*parents, command.name)
            if command.plumbing:
                lines.append(
                    fill(
                        command.help,
                        width=78,
                        initial_indent=f"    {' '.join(path):19}",
                        subsequent_indent=" " * 23,
                    )
                )
            else:
                add_entries(command.children, path)

    add_entries(commands, ())
    return "\n".join(lines)


def _prefix(args: argparse.Namespace) -> str:
    path: tuple[str, ...] = getattr(args, "command_path", ())
    return " ".join(("orchestra", *path))


def run(args: argparse.Namespace, extra: Sequence[str] = ()) -> int:
    handler: Callable[[argparse.Namespace], int] = args.handler
    if getattr(args, "passthrough", False):
        args.extra = list(extra)
    try:
        return handler(args)
    except CommandError as error:
        return fail(args, error.message, error.exit_code)
    except OrchestraError as error:
        return fail(args, str(error))


def fail(args: argparse.Namespace, message: str, code: int = 2) -> int:
    print(f"{_prefix(args)}: {message}", file=sys.stderr)
    return code


def emit_json(payload: object, *, compact: bool = False) -> None:
    if compact:
        print(json.dumps(payload, separators=(",", ":")))
    else:
        print(json.dumps(payload, indent=2))
