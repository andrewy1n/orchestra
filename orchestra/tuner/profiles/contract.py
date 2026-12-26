"""The contract between profile discovery and one stack detector."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol, runtime_checkable

from orchestra.tools.errors import OrchestraError

CheckKind = Literal["static", "dynamic"]
FirstLevel = Literal["commit", "task-close", "phase-verify", "land"]


class ProfileError(OrchestraError, RuntimeError):
    """A profile cannot be proposed."""


@dataclass(frozen=True)
class ProposedCheck:
    stack: str
    name: str
    directory: str
    kind: CheckKind
    command: str
    level: FirstLevel
    setup_dir: str | None = None


@dataclass(frozen=True)
class Setup:
    """An install step that the checks of one stack in one directory need."""

    stack: str
    directory: str
    guarded: str
    full: str


@dataclass(frozen=True)
class Skip:
    directory: str
    reason: str


@dataclass(frozen=True)
class Detection:
    checks: tuple[ProposedCheck, ...] = ()
    setups: tuple[Setup, ...] = ()
    skipped: tuple[Skip, ...] = ()
    unit_runner: tuple[str, ...] | None = None


def join(directory: str, name: str) -> str:
    return f"{directory}/{name}" if directory else name


@dataclass(frozen=True)
class Repository:
    """The git-tracked files of one repository. The root directory is ``""``."""

    root: Path
    tracked: frozenset[str]

    def has(self, directory: str, name: str) -> bool:
        return join(directory, name) in self.tracked

    def read(self, directory: str, name: str) -> str:
        path = join(directory, name)
        try:
            return (self.root / path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            raise ProfileError(f"cannot read {path}: {error}") from error

    def nearest(self, directory: str, names: Sequence[str]) -> tuple[str, str] | None:
        """The closest directory at or above ``directory`` that tracks one of ``names``."""
        current = directory
        while True:
            for name in names:
                if self.has(current, name):
                    return current, name
            if not current:
                return None
            current = current.rpartition("/")[0]


@runtime_checkable
class Detector(Protocol):
    markers: tuple[str, ...]

    def detect(self, repository: Repository, directories: tuple[str, ...]) -> Detection: ...
