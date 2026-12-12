"""Handlers for `orchestra coverage-map`."""

from __future__ import annotations

import argparse
from pathlib import Path

from orchestra.canon.errors import StoreError
from orchestra.canon.project import StoreBindingError
from orchestra.canon.workspace import Access, data_dir
from orchestra.conductor.cli.options import open_project, work_dir
from orchestra.tools.command_kit import Command, CommandError, emit_json
from orchestra.tuner.selection.coverage_map import build_coverage_map
from orchestra.tuner.selection.coverage_map_fetch import fetch_coverage_map

_FAILURES = (OSError, RuntimeError, StoreBindingError, StoreError, ValueError)
_BATCHES = (
    ("--confcutdir=tests/canon", "tests/canon"),
    ("--confcutdir=tests/tuner", "tests/tuner"),
    ("tests", "--ignore=tests/canon", "--ignore=tests/tuner"),
)


def _configure_build(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--cwd", default=None, help="Project root (default: cwd)")
    parser.add_argument("--out", required=True, help="Path of the coverage map to write")


def _configure_fetch(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--cwd", default=None, help="Project root (default: cwd)")
    parser.add_argument("--store", default=None, metavar="DIR", help="Store repo root")


def _build(args: argparse.Namespace) -> int:
    root = work_dir(args).resolve()
    out = Path(args.out).expanduser()
    try:
        built = build_coverage_map(root, out, pytest_batches=_BATCHES)
    except _FAILURES as error:
        raise CommandError(f"cannot build the coverage map: {error}") from error
    emit_json(
        {
            "ok": True,
            "op": "coverage-map-build",
            "path": str(out),
            "commit": built.commit,
            "sources": len(built.entries),
        }
    )
    return 0


def _fetch(args: argparse.Namespace) -> int:
    root = work_dir(args).resolve()
    try:
        store_dir = data_dir(open_project(args, root, Access.READ))
        stored = fetch_coverage_map(root, store_dir)
    except _FAILURES as error:
        raise CommandError(f"cannot fetch the coverage map: {error}") from error
    emit_json({"ok": True, "op": "coverage-map-fetch", "path": str(stored)})
    return 0


def commands() -> list[Command]:
    return [
        Command(
            "coverage-map",
            "Build or fetch the source-to-test coverage map",
            children=(
                Command(
                    "build",
                    "Run the tests with coverage and write the map",
                    _configure_build,
                    _build,
                ),
                Command(
                    "fetch",
                    "Store the newest scheduled-CI map next to the canon store",
                    _configure_fetch,
                    _fetch,
                ),
            ),
        )
    ]
