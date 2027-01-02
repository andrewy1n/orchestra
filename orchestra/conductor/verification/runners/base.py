"""The check runner plugin contract and its shared value types."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

from orchestra.canon.types import JsonObject
from orchestra.tools.errors import OrchestraError
from orchestra.tuner.plugins.work import RunnerReport, TestWork


@dataclass(frozen=True)
class RunnerContext:
    root: Path
    work: TestWork
    config: JsonObject
    env: Mapping[str, str]
    workers: int
    live_output: Path | None = None
    times_path: Path | None = None
    timeout_s: float = 0.0


@dataclass(frozen=True)
class RunnerEstimate:
    queue_s: float | None = None
    run_s: float | None = None
    reason: str = ""
    remote: bool = False

    @property
    def available(self) -> bool:
        return not self.reason and self.queue_s is not None and self.run_s is not None

    @classmethod
    def unavailable(cls, reason: str) -> RunnerEstimate:
        return cls(reason=reason)


@runtime_checkable
class CheckRunner(Protocol):
    def estimate(self, context: RunnerContext) -> RunnerEstimate: ...

    def start(self, context: RunnerContext, admit: Callable[[], None]) -> object: ...

    def poll(self, handle: object) -> bool: ...

    def collect(self, handle: object) -> RunnerReport: ...

    def cancel(self, handle: object) -> None: ...


class RunnerFault(OrchestraError, RuntimeError):
    """A check runner operation failed; the check fails and names the runner."""

    def __init__(self, runner: str, cause: object) -> None:
        self.runner = runner
        self.cause = cause
        message = _cause_text(cause)
        super().__init__(f"runner {runner} failed: {message}")

    @property
    def cause_text(self) -> str:
        return _cause_text(self.cause)


class RunnerAdmissionError(OrchestraError, RuntimeError):
    """The check could not enter the host slot before its tests started."""


def _cause_text(cause: object) -> str:
    if isinstance(cause, BaseException):
        text = str(cause)
        return f"{type(cause).__name__}: {text}" if text else type(cause).__name__
    return str(cause)
