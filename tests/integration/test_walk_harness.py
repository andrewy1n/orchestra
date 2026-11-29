from __future__ import annotations

from pathlib import Path

from tests.integration.walk_support import build_world

PATCH_MARKERS = ("monkeypatch", "mock.patch", "unittest.mock", "setattr(")


def test_stubs_only_agent_and_github() -> None:
    world = build_world()

    assert world.shimmed() == ["gh"]
    support = Path(__file__).with_name("walk_support.py").read_text(encoding="utf-8")
    assert not [marker for marker in PATCH_MARKERS if marker in support]
