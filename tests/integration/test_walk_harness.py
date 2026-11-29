from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from tests.integration.walk_support import build_world

PATCH_MARKERS = ("monkeypatch", "mock.patch", "unittest.mock", "setattr(")


def test_stubs_only_agent_and_github(tmp_path: Path) -> None:
    world = build_world(tmp_path)

    assert world.shimmed() == ["gh"]
    support = Path(__file__).with_name("walk_support.py").read_text(encoding="utf-8")
    assert not [marker for marker in PATCH_MARKERS if marker in support]


def test_worlds_are_removed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    system_temp = tmp_path / "system-temp"
    system_temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(system_temp))
    root = tmp_path / "worlds"
    root.mkdir()

    world = build_world(root)

    assert world.root.is_relative_to(root)
    assert world.repo.is_relative_to(root)
    assert list(system_temp.iterdir()) == []
