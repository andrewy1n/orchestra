from __future__ import annotations

import os
import sys
import tarfile
from collections.abc import Mapping, Sequence
from pathlib import Path

from orchestra.tools.git import Git

PIN_ENV = "ORCHESTRA_PINNED_CODE"
PACKAGE = "orchestra"

_BOOTSTRAP = (
    "import runpy, sys; "
    "sys.path.insert(0, sys.argv[1]); "
    "module = sys.argv[2]; "
    "sys.argv = [module, *sys.argv[3:]]; "
    "runpy.run_module(module, run_name='__main__', alter_sys=True)"
)


def export(repo: Path, destination: Path) -> Path:
    destination.mkdir(parents=True, exist_ok=True)
    archive = destination / f".{PACKAGE}.tar"
    Git(repo).text("archive", "--format=tar", f"--output={archive}", "HEAD", PACKAGE)
    try:
        with tarfile.open(archive) as bundle:
            if hasattr(tarfile, "data_filter"):
                bundle.extractall(destination, filter="data")
            else:
                bundle.extractall(destination)
    finally:
        archive.unlink(missing_ok=True)
    return destination


def module_argv(code: Path | None, module: str, args: Sequence[str]) -> list[str]:
    if code is None:
        return [sys.executable, "-m", module, *args]
    return [sys.executable, "-c", _BOOTSTRAP, str(code), module, *args]


def pinned_path(env: Mapping[str, str] | None = None) -> Path | None:
    value = (os.environ if env is None else env).get(PIN_ENV)
    return Path(value) if value else None


def with_pin(code: Path, env: Mapping[str, str] | None = None) -> dict[str, str]:
    return {**(os.environ if env is None else env), PIN_ENV: str(code)}


def without_pin(env: Mapping[str, str]) -> dict[str, str]:
    return {key: value for key, value in env.items() if key != PIN_ENV}
