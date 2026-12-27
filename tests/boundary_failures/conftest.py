from __future__ import annotations

import os
import shlex
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest

GIT_STDERR = "fatal: injected git failure"
Inject = Callable[[str, tuple[str, ...]], None]


@pytest.fixture
def fail_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Inject:
    def inject(command: str, operands: tuple[str, ...]) -> None:
        real = shutil.which("git")
        assert real is not None
        directory = tmp_path / "tools"
        directory.mkdir()
        script = directory / "git"
        matches = "|".join(shlex.quote(operand) for operand in operands)
        script.write_text(
            "#!/bin/sh\n"
            f'if [ "$1" = {shlex.quote(command)} ]; then\n'
            '  for arg in "$@"; do\n'
            f'    case "$arg" in {matches}) echo {shlex.quote(GIT_STDERR)} >&2; exit 128;; esac\n'
            "  done\n"
            "fi\n"
            f'exec {shlex.quote(real)} "$@"\n',
            encoding="utf-8",
        )
        script.chmod(0o755)
        monkeypatch.setenv("PATH", f"{directory}{os.pathsep}{os.environ['PATH']}")

    return inject
