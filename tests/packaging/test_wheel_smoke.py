from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from installer import matrix
<<<<<<< HEAD
from orchestra.tools import Git
=======
>>>>>>> d3ff9e015 (feat(test-layout-and-catalog-split): reorganize-subsystem-tests)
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
<<<<<<< HEAD


def test_default_smoke_fails_when_checkout_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    Git(checkout).text("init")
    tracked = checkout / "tracked"
    tracked.write_text("original", encoding="utf-8")
    Git(checkout).text("add", "tracked")
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").touch()
    monkeypatch.setattr(wheel_smoke, "ROOT", checkout)

    def smoke(supplied_wheel: Path | None, dist: Path, base: dict[str, str]) -> int:
        tracked.write_text("changed", encoding="utf-8")
        return 0

    monkeypatch.setattr(wheel_smoke, "_smoke", smoke)
    assert wheel_smoke.main(["--dist", str(dist)]) == 1
    assert "wheel smoke changed the checkout status" in capsys.readouterr().err
=======
>>>>>>> d3ff9e015 (feat(test-layout-and-catalog-split): reorganize-subsystem-tests)
