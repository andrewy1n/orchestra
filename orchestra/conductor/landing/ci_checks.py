from __future__ import annotations

import os
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Protocol, TypeGuard

from orchestra.tools import RunTimeout, run_subprocess


class CheckListError(ValueError):
    pass


@dataclass(frozen=True)
class Check:
    name: str
    command: str
    cwd: str = ""
    timeout: int = 1800


@dataclass(frozen=True)
class CheckList:
    python: str
    checks: tuple[Check, ...]


def _is_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _is_table(value: object) -> TypeGuard[dict[str, object]]:
    return isinstance(value, dict)


def load_checks(path: Path) -> CheckList:
    try:
        if sys.version_info >= (3, 11):
            import tomllib
        else:
            import tomli as tomllib
    except ImportError as error:
        raise CheckListError(
            "tomli is required on Python < 3.11 to read the CI check list"
        ) from error

    try:
        data: dict[str, object] = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise CheckListError(f"{path}: {error}") from error
    python = data.get("python")
    if not isinstance(python, str) or not python.strip():
        raise CheckListError(f"{path}: missing python")
    raw = data.get("check")
    if not _is_list(raw) or not raw:
        raise CheckListError(f"{path}: no checks")
    checks: list[Check] = []
    seen: set[str] = set()
    for item in raw:
        if not _is_table(item):
            raise CheckListError(f"{path}: check is not a table")
        name = item.get("name")
        command = item.get("command")
        cwd = item.get("cwd", "")
        if not isinstance(name, str) or not name.strip():
            raise CheckListError(f"{path}: check without a name")
        if name in seen:
            raise CheckListError(f"{path}: duplicate check {name}")
        if not isinstance(command, str) or not command.strip():
            raise CheckListError(f"{path}: check {name} has an empty command")
        if not isinstance(cwd, str):
            raise CheckListError(f"{path}: check {name} has a cwd that is not text")
        timeout = item.get("timeout", 1800)
        if not isinstance(timeout, int) or isinstance(timeout, bool) or timeout <= 0:
            raise CheckListError(
                f"{path}: check {name} has a timeout that is not a positive integer"
            )
        seen.add(name)
        checks.append(Check(name=name, command=command.strip(), cwd=cwd.strip(), timeout=timeout))
    return CheckList(python=python, checks=tuple(checks))


class CheckResult(Protocol):
    @property
    def returncode(self) -> int: ...


@dataclass(frozen=True)
class _TimedOut:
    returncode: int = 124


CheckRunner = Callable[..., CheckResult]


def _shell_runner(
    command: str, *, cwd: Path, env: Mapping[str, str], timeout: int, name: str
) -> CheckResult:
    try:
        result = run_subprocess(
            ["sh", "-c", command],
            cwd=cwd,
            input=None,
            timeout=timeout,
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )
    except RunTimeout:
        message = f"check {name} timed out after {timeout}s\n"
        sys.stderr.write(message)
        sys.stderr.flush()
        return _TimedOut()
    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    sys.stdout.flush()
    sys.stderr.flush()
    return result


def run_checks(root: Path, checks: CheckList, *, runner: CheckRunner | None = None) -> list[str]:
    env = {**os.environ, "UV_PYTHON": checks.python}
    print(f"ci python {checks.python}", flush=True)
    failures: list[str] = []
    for check in checks.checks:
        cwd = root / check.cwd if check.cwd else root
        run = (
            runner
            if runner is not None
            else partial(_shell_runner, timeout=check.timeout, name=check.name)
        )
        if run(check.command, cwd=cwd, env=env).returncode != 0:
            failures.append(check.name)
    return failures
