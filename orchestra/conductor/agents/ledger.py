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
from orchestra.tools.errors import OrchestraError
from orchestra.tools.git import Git

Clock = Callable[[], float]

_ERROR_KINDS: tuple[ErrorKind, ...] = get_args(ErrorKind)


class LedgerError(OrchestraError, RuntimeError):
    pass


@dataclass(frozen=True)
class JobStart:
    job: str
    runner: str
    pool: tuple[str, ...]
    at: float
    phase: str | None = None
    role: str | None = None
    task: str | None = None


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

    def start(
        self,
        runner: str,
        pool: Sequence[str],
        phase: str | None = None,
        role: str | None = None,
        task: str | None = None,
    ) -> str:
        """Return the job id that `end` takes.

        `phase`, `role`, and `task` tag the line when set. Older readers ignore them.
        """
        job = uuid.uuid4().hex
        entry: JsonObject = {
            "event": "start",
            "job": job,
            "runner": runner,
            "pool": list(pool),
            "at": self._clock(),
        }
        if phase is not None:
            entry["phase"] = phase
        if role is not None:
            entry["role"] = role
        if task is not None:
            entry["task"] = task
        self._append(entry)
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
                    if len(names) == len(pool) and _optional_texts(
                        entry, ("phase", "role", "task")
                    ):
                        return JobStart(
                            job,
                            runner,
                            names,
                            float(at),
                            _text_or_none(entry, "phase"),
                            _text_or_none(entry, "role"),
                            _text_or_none(entry, "task"),
                        )
                if event == "end":
                    for kind in _ERROR_KINDS:
                        if entry.get("error_kind") == kind:
                            return JobEnd(job, runner, kind, float(at))
        raise LedgerError(f"{self.path}:{number} is not a runner ledger line")


def _optional_texts(entry: dict[str, object], keys: tuple[str, ...]) -> bool:
    return all(_is_optional_text(entry.get(key)) for key in keys)


def _is_optional_text(value: object) -> bool:
    return value is None or isinstance(value, str)


def _text_or_none(entry: dict[str, object], key: str) -> str | None:
    value = entry.get(key)
    return value if isinstance(value, str) else None
