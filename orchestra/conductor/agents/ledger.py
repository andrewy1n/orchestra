"""When each runner started and ended a job, shared by every phase of a repository."""

from __future__ import annotations

import fcntl
import json
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import get_args

from orchestra.canon.types import JsonObject
from orchestra.conductor.agents.base import is_array, is_object
from orchestra.conductor.agents.types import ErrorKind
from orchestra.tools.cli_tool import read_json
from orchestra.tools.git import Git

Clock = Callable[[], float]

_ERROR_KINDS: tuple[ErrorKind, ...] = get_args(ErrorKind)


class LedgerError(RuntimeError):
    pass


@dataclass(frozen=True)
class JobStart:
    job: str
    runner: str
    pool: tuple[str, ...]
    at: float


@dataclass(frozen=True)
class JobEnd:
    job: str
    runner: str
    error_kind: ErrorKind
    at: float


LedgerLine = JobStart | JobEnd


def ledger_path(repo: Path) -> Path:
    return Git(repo).common_dir() / "orchestra" / "deliver" / "runners.jsonl"


class Ledger:
    def __init__(self, path: Path, clock: Clock = time.time) -> None:
        self.path: Path = path
        self._clock: Clock = clock

    def start(self, runner: str, pool: Sequence[str]) -> str:
        """Return the job id that `end` takes."""
        job = uuid.uuid4().hex
        self._append(
            {
                "event": "start",
                "job": job,
                "runner": runner,
                "pool": list(pool),
                "at": self._clock(),
            }
        )
        return job

    def end(self, job: str, runner: str, error_kind: ErrorKind) -> None:
        self._append(
            {
                "event": "end",
                "job": job,
                "runner": runner,
                "error_kind": error_kind,
                "at": self._clock(),
            }
        )

    def lines(self) -> list[LedgerLine]:
        if not self.path.exists():
            return []
        with self.path.open(encoding="utf-8") as ledger:
            fcntl.flock(ledger, fcntl.LOCK_SH)
            text = ledger.read()
        return [self._parse(number, line) for number, line in enumerate(text.splitlines(), 1)]

    def _append(self, entry: JsonObject) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as ledger:
            fcntl.flock(ledger, fcntl.LOCK_EX)
            ledger.write(json.dumps(entry) + "\n")
            ledger.flush()

    def _parse(self, number: int, line: str) -> LedgerLine:
        entry: object = read_json(line)
        if is_object(entry):
            event, job, runner, at = (entry.get(key) for key in ("event", "job", "runner", "at"))
            if isinstance(job, str) and isinstance(runner, str) and isinstance(at, (int, float)):
                pool = entry.get("pool")
                if event == "start" and is_array(pool):
                    names = tuple(name for name in pool if isinstance(name, str))
                    if len(names) == len(pool):
                        return JobStart(job, runner, names, float(at))
                if event == "end":
                    for kind in _ERROR_KINDS:
                        if entry.get("error_kind") == kind:
                            return JobEnd(job, runner, kind, float(at))
        raise LedgerError(f"{self.path}:{number} is not a runner ledger line")
