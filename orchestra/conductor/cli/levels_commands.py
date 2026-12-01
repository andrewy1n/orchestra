"""Handlers for `orchestra levels`."""

from __future__ import annotations

import argparse

from orchestra.conductor.cli.options import work_dir
from orchestra.conductor.landing import ci_parity
from orchestra.tools.command_kit import Command, emit_json


def _configure_parity(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--cwd", default=None, help="Project root (default: cwd)")


def _parity(args: argparse.Namespace) -> int:
    found = ci_parity.problems(work_dir(args))
    emit_json({"ok": not found, "problems": found})
    return 1 if found else 0


def commands() -> list[Command]:
    return [
        Command(
            "levels",
            "Level checks and CI parity",
            children=(
                Command(
                    "parity",
                    "Fail when the CI workflow and the check catalog disagree",
                    configure=_configure_parity,
                    handle=_parity,
                ),
            ),
        )
    ]
