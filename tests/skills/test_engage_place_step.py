from __future__ import annotations

from conftest import REPO_ROOT


def test_align_points_at_init_and_writes_nothing_until_go():
    text = (REPO_ROOT / "skills" / "align" / "SKILL.md").read_text()
    assert "`init`" in text
    assert "until the user says go" in text
    assert "orchestra place" not in text
