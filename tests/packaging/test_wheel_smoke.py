from __future__ import annotations

import os
import subprocess
import zipfile
from pathlib import Path

import pytest

from installer import matrix
from orchestra.tools import Git
from scripts import wheel_smoke

ROOT = Path(__file__).resolve().parents[2]


def test_packaging_fails_when_the_frontend_bundle_is_missing() -> None:
    index = ROOT / "dashboard" / "frontend" / "dist" / "index.html"
    assert index.is_file(), f"{index} is missing; run `npm run build` in dashboard/frontend first"


def test_missing_provider_matrix_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(matrix, "MATRIX_PATH", tmp_path / "providers.json")

    with pytest.raises(matrix.MatrixError, match="cannot read provider matrix"):
        matrix.load_matrix()


def test_wheel_missing_providers_json_fails_smoke(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    built = _build_wheel(tmp_path / "built")
    stripped = _strip_providers(built, tmp_path / "stripped.whl")

    assert wheel_smoke.main(["--wheel", str(built)]) == 0
    capsys.readouterr()
    assert wheel_smoke.main(["--wheel", str(stripped)]) != 0
    captured = capsys.readouterr()
    output = f"{captured.out}\n{captured.err}"
    assert "cannot read provider matrix" in output
    assert "providers.json" in output


def test_base_env_removes_checkout_from_pythonpath(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    monkeypatch.setenv(
        "PYTHONPATH",
        os.pathsep.join((str(ROOT), str(ROOT / "orchestra"), str(outside))),
    )

    env = wheel_smoke._base_env()
    kept = [Path(entry).resolve() for entry in env["PYTHONPATH"].split(os.pathsep) if entry]

    assert ROOT.resolve() not in kept
    assert (ROOT / "orchestra").resolve() not in kept
    assert outside.resolve() in kept


def _build_wheel(destination: Path) -> Path:
    destination.mkdir()
    built = subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(destination)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert built.returncode == 0, (built.stderr or built.stdout).strip().splitlines()[-1]
    wheels = sorted(destination.glob("*.whl"))
    assert len(wheels) == 1, [path.name for path in wheels]
    return wheels[0]


def _strip_providers(wheel: Path, destination: Path) -> Path:
    found = False
    with zipfile.ZipFile(wheel) as source, zipfile.ZipFile(destination, "w") as output:
        for info in source.infolist():
            if info.filename.endswith("installer/providers.json"):
                found = True
                continue
            output.writestr(info, source.read(info.filename))
    assert found, "providers.json was not in the wheel"
    return destination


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
