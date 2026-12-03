from __future__ import annotations

import os
import selectors
import time
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import ClassVar

from orchestra.canon.project_config import load_project_config
from orchestra.conductor.verification.levels.runner import (
    TIMEOUT,
    CheckOutcome,
    LevelTiming,
    TriggerRun,
    run_check,
)
from orchestra.tools import CliTool, RunTimeout
from orchestra.tools.cli_tool import ProcessHandle
from orchestra.tools.errors import ToolTimeoutError
from orchestra.tuner.catalog import SelectedCheck, expand_files, select_checks

EDIT_TRIGGER = "edit"
CANCELLED = "cancelled"
OUTPUT_TAIL_LIMIT = 4000
_READ_BYTES = 65536
_DRAIN_READS = 16
_POLL_S = 0.05


class _Shell(CliTool):
    executable: ClassVar[str] = "sh"


@dataclass(frozen=True)
class _Exit:
    returncode: int


class _Tail:
    def __init__(self) -> None:
        self._data = bytearray()

    def read(self, descriptor: int) -> bool:
        try:
            chunk = os.read(descriptor, _READ_BYTES)
        except BlockingIOError:
            return False
        self._data += chunk
        del self._data[:-OUTPUT_TAIL_LIMIT]
        return bool(chunk)

    def drain(self, descriptor: int) -> None:
        for _ in range(_DRAIN_READS):
            if not self.read(descriptor):
                return

    def text(self) -> str:
        return self._data.decode("utf-8", errors="replace")


def _follow(process: ProcessHandle, descriptor: int, tail: _Tail, timeout: float) -> int:
    deadline = time.monotonic() + timeout
    with selectors.DefaultSelector() as selector:
        selector.register(descriptor, selectors.EVENT_READ)
        while (returncode := process.returncode) is None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ToolTimeoutError(f"process timed out after {timeout}s", [], None, "")
            if selector.select(min(remaining, _POLL_S)) and not tail.read(descriptor):
                return process.wait(max(deadline - time.monotonic(), 0))
        return returncode


def _run_in_group(
    command: str, *, cwd: Path, env: Mapping[str, str], timeout: float, tail: _Tail
) -> _Exit:
    reader, writer = os.pipe()
    try:
        os.set_blocking(reader, False)
        try:
            process = _Shell(cwd).start_process(
                [_Shell.executable, "-c", command], env=env, stdout=writer
            )
        finally:
            os.close(writer)
        try:
            return _Exit(_follow(process, reader, tail, timeout))
        except ToolTimeoutError as error:
            raise RunTimeout(command, timeout) from error
        finally:
            if process.returncode is None:
                process.kill_group()
                process.wait()
            tail.drain(reader)
    finally:
        os.close(reader)


def _run_within(
    root: Path,
    selected: SelectedCheck,
    edited: str,
    env: Mapping[str, str],
    deadline: float,
) -> CheckOutcome:
    out_of_budget: list[bool] = []
    tail = _Tail()

    def runner(command: str, *, cwd: Path, env: Mapping[str, str], timeout: int) -> _Exit:
        remaining = deadline - time.monotonic()
        out_of_budget.append(remaining <= timeout)
        if remaining <= 0:
            raise RunTimeout(command, 0)
        return _run_in_group(command, cwd=cwd, env=env, timeout=min(timeout, remaining), tail=tail)

    check = selected.check
    if check.command is not None and not check.scope:
        check = replace(check, command=expand_files(check.command, [edited]))
    outcome = run_check(root, replace(selected, check=check), env, runner, lambda: (edited,))
    outcome = replace(outcome, output_tail=tail.text())
    if outcome.status == TIMEOUT and any(out_of_budget):
        return replace(
            outcome,
            status=CANCELLED,
            exit_code=None,
            timed_out=False,
            reason="level budget reached",
        )
    return outcome


def _repo_path(root: Path, edited: Path) -> str | None:
    base = root.resolve()
    target = (base / edited).resolve()
    if not target.is_relative_to(base):
        return None
    return target.relative_to(base).as_posix()


def run_edit(root: Path, edited: Path) -> TriggerRun:
    path = _repo_path(root, edited)
    if path is None:
        return TriggerRun(outcomes=(), levels=())
    config = load_project_config(root)
    env = dict(os.environ)
    levels = [level for level in config.levels.values() if level.trigger == EDIT_TRIGGER]
    started = time.monotonic()
    deadlines = {level.name: started + level.budget for level in levels}
    outcomes = tuple(
        _run_within(root, selected, path, env, min(deadlines[name] for name in selected.levels))
        for selected in select_checks(config, EDIT_TRIGGER)
    )
    finished = time.monotonic()
    timings: list[LevelTiming] = []
    for level in levels:
        mine = [o for o in outcomes if level.name in o.levels]
        spent = sum(o.duration_s for o in mine)
        expired = finished >= deadlines[level.name] and any(o.status == CANCELLED for o in mine)
        timings.append(
            LevelTiming(level.name, spent, level.budget, expired or spent > level.budget)
        )
    return TriggerRun(outcomes=outcomes, levels=tuple(timings))
