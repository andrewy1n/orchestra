from __future__ import annotations

import subprocess
from importlib.metadata import entry_points
from pathlib import Path

import pytest

from scripts import wheel_smoke

_ENTRY_POINT_GROUPS = (
    "canon.schemas",
    "orchestra.tuner.verify",
    "orchestra.tuner.profiles",
    "orchestra.conductor.land",
    "orchestra.conductor.merge_evidence",
    "orchestra.conductor.agent",
    "orchestra.conductor.check_runner",
    "orchestra.plugin_api",
)


@pytest.mark.parametrize("group", _ENTRY_POINT_GROUPS)
def test_entry_point_group_loads(group: str) -> None:
    entries = entry_points(group=group)
    assert entries, group
    for entry in entries:
        entry.load()


def test_smoke_checks_entry_points_and_storeless_hooks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    python = tmp_path / "venv" / "bin" / "python"
    invocations: list[tuple[list[str], Path, str | None]] = []

    def run(
        command: list[str], *, cwd: Path, env: dict[str, str], stdin: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        invocations.append((command, cwd, stdin))
        return subprocess.CompletedProcess(command, 0, stdout="claude")

    monkeypatch.setattr(wheel_smoke, "_run", run)
    monkeypatch.setattr(wheel_smoke, "_root_check", lambda *args: True)

    assert wheel_smoke._checks(tmp_path, python.parent.parent, python, {}) == 0
    work = tmp_path / "work"
    for hook in ("hook-start", "hook-stop"):
        assert ([str(python.with_name("orchestra")), hook], work, "{}") in invocations
    loaders = [
        command[2]
        for command, cwd, _ in invocations
        if cwd == work and command[:2] == [str(python), "-c"] and "entry_points" in command[2]
    ]
    assert len(loaders) == 1
    for group in _ENTRY_POINT_GROUPS:
        assert repr(group) in loaders[0]


def test_smoke_initializes_and_validates_the_same_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    python = tmp_path / "venv" / "bin" / "python"
    invocations: list[tuple[list[str], Path]] = []

    def run(
        command: list[str], *, cwd: Path, env: dict[str, str], stdin: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        invocations.append((command, cwd))
        return subprocess.CompletedProcess(command, 0, stdout="claude")

    monkeypatch.setattr(wheel_smoke, "_run", run)
    monkeypatch.setattr(wheel_smoke, "_root_check", lambda *args: True)

    assert wheel_smoke._checks(tmp_path, python.parent.parent, python, {}) == 0
    canon = str(python.with_name("canon"))
    repo = tmp_path / "repo"
    init = [
        index
        for index, (command, cwd) in enumerate(invocations)
        if command[:2] == [canon, "init"] and cwd == repo and "score,conductor,tuner" in command
    ]
    validate = [
        index
        for index, (command, cwd) in enumerate(invocations)
        if command[:2] == [canon, "validate"] and cwd == repo
    ]
    assert len(init) == 1
    assert len(validate) == 1
    assert init[0] < validate[0]
