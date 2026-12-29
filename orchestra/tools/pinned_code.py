from __future__ import annotations

import os
import sys
import tarfile
from collections.abc import Mapping, Sequence
from pathlib import Path

from orchestra.tools.errors import OrchestraError
from orchestra.tools.git import Git

PIN_ENV = "ORCHESTRA_PINNED_CODE"
PACKAGE = "orchestra"


class PinError(OrchestraError, RuntimeError):
    """The orchestra code of a delivery cannot be pinned."""


_BOOTSTRAP = (
    "import runpy, sys; "
    "sys.path.insert(0, sys.argv[1]); "
    "module = sys.argv[2]; "
    "sys.argv = [module, *sys.argv[3:]]; "
    "runpy.run_module(module, run_name='__main__', alter_sys=True)"
)


def export(repo: Path, destination: Path) -> Path:
    if not hasattr(tarfile, "data_filter"):
        raise PinError("this Python has no tarfile data filter; use Python 3.11.4 or later")
    destination.mkdir(parents=True, exist_ok=True)
    archive = destination / f".{PACKAGE}.tar"
    Git(repo).text("archive", "--format=tar", f"--output={archive}", "HEAD", PACKAGE)
    try:
        with tarfile.open(archive) as bundle:
            bundle.extractall(destination, filter="data")
    finally:
        archive.unlink(missing_ok=True)
    return destination


def module_argv(code: Path | None, module: str, args: Sequence[str]) -> list[str]:
    if code is None:
        return [sys.executable, "-m", module, *args]
    return [sys.executable, "-c", _BOOTSTRAP, str(code), module, *args]


def isolated_module_argv(code: Path, module: str, args: Sequence[str]) -> list[str]:
    """Run `module` from `code` without importing from the working directory or PYTHONPATH."""
    return [sys.executable, "-I", "-c", _BOOTSTRAP, str(code), module, *args]


def current_code() -> Path:
    """Return the directory that holds the orchestra code this process runs."""
    pinned = pinned_path()
    return pinned.resolve() if pinned is not None else Path(__file__).resolve().parents[2]


def pinned_path(env: Mapping[str, str] | None = None) -> Path | None:
    value = (os.environ if env is None else env).get(PIN_ENV)
    return Path(value) if value else None


def with_pin(code: Path, env: Mapping[str, str] | None = None) -> dict[str, str]:
    return {**(os.environ if env is None else env), PIN_ENV: str(code)}


def without_pin(env: Mapping[str, str]) -> dict[str, str]:
    return {key: value for key, value in env.items() if key != PIN_ENV}
