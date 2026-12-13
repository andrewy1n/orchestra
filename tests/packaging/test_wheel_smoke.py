from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from installer import matrix
from scripts import wheel_smoke


def test_missing_provider_matrix_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(matrix, "MATRIX_PATH", tmp_path / "providers.json")

    with pytest.raises(matrix.MatrixError, match="cannot read provider matrix"):
        matrix.load_matrix()


def test_supplied_wheel_skips_build(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wheel = tmp_path / "orchestra-1.0.0-py3-none-any.whl"
    commands: list[list[str]] = []

    def run(
        command: list[str], *, cwd: Path, env: dict[str, str], stdin: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        if command[:2] == ["uv", "venv"]:
            python = Path(command[2]) / "bin" / "python"
            python.parent.mkdir(parents=True)
            python.touch()
        return subprocess.CompletedProcess(command, 0)

    def unexpected_build(source: Path, env: dict[str, str], dist: Path) -> Path:
        pytest.fail(f"unexpected wheel build in {source}")

    monkeypatch.setattr(wheel_smoke, "_run", run)
    monkeypatch.setattr(wheel_smoke, "_build_wheel", unexpected_build)
    monkeypatch.setattr(wheel_smoke, "_checks", lambda *args: 0)

    assert wheel_smoke.main(["--wheel", str(wheel)]) == 0
    assert [command[:3] for command in commands[1:]] == [["uv", "pip", "install"]]
    assert commands[1][-1] == str(wheel)
