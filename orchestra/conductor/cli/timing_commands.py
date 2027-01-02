"""Handlers for `orchestra test-times`."""

from __future__ import annotations

import argparse
from pathlib import Path

from orchestra.conductor.cli.options import open_project, work_dir
from orchestra.tools.command_kit import Command, CommandError, emit_json


def _configure_seed(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--cwd", default=None, help="Project root (default: cwd)")
    parser.add_argument("--store", default=None, metavar="DIR", help="Store repo root")
    parser.add_argument("--log", required=True, help="Saved pytest or `gh run view --log` output")


def _seed(args: argparse.Namespace) -> int:
    from orchestra.canon.check_run import read_check_runs
    from orchestra.canon.errors import StoreError
    from orchestra.canon.project import StoreBindingError
    from orchestra.canon.workspace import Access, data_dir
    from orchestra.tuner.selection.durations import (
        TIMES_FILENAME,
        DurationLogError,
        TestTimesError,
        read_duration_log,
        seed_test_times,
    )

    root = work_dir(args).resolve()
    log_path = Path(args.log).expanduser()
    try:
        log = read_duration_log(log_path)
        project = open_project(args, root, Access.WRITE)
        runs = read_check_runs(project.records())
        path = data_dir(project) / TIMES_FILENAME
        stored = seed_test_times(path, log, runs)
    except (
        DurationLogError,
        OSError,
        RuntimeError,
        StoreBindingError,
        StoreError,
        TestTimesError,
        ValueError,
    ) as error:
        raise CommandError(f"cannot seed test times: {error}") from error
    emit_json(
        {
            "ok": True,
            "op": "test-times-seed",
            "path": str(path),
            "files": len(log.files),
            "speed": stored.machine_speed,
        }
    )
    return 0


def commands() -> list[Command]:
    return [
        Command(
            "test-times",
            "Record test durations and machine speed",
            children=(
                Command(
                    "seed",
                    "Fill CI seconds from a saved log and speed from recorded passes",
                    _configure_seed,
                    _seed,
                ),
            ),
        )
    ]
