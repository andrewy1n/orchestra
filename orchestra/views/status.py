"""CLI wiring for `orchestra status`."""

from __future__ import annotations

import argparse
from pathlib import Path

from orchestra.tools.command_kit import Command, CommandError


def _configure(status: argparse.ArgumentParser) -> None:
    status.add_argument(
        "directory", nargs="?", default=None, help="Project directory (default: current directory)"
    )
    status.add_argument("--count", action="store_true", help="Print only the total needs-you count")


def _status(args: argparse.Namespace) -> int:
    from orchestra.canon.errors import StoreError
    from orchestra.canon.workspace import Access, open_for_command
    from orchestra.views.read.status_scope import status_count, status_lines

    start = Path(args.directory) if args.directory else Path.cwd()
    target = open_for_command(start, Access.READ)
    try:
        if args.count:
            print(status_count(target))
            return 0
        for line in status_lines(target):
            print(line)
    except (StoreError, OSError) as exc:
        raise CommandError(str(exc), 1) from exc
    return 0


def commands() -> list[Command]:
    return [
        Command(
            "status",
            "Print running, ready, and needs-you counts per effort",
            configure=_configure,
            handle=_status,
        )
    ]
