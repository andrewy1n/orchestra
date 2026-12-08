from __future__ import annotations

import pytest
from conftest import REPO_ROOT

LINE_CAP = 150
CAPPED_SKILLS = (
    "align",
    "plan",
    "deliver",
    "close",
)
DELIVER = REPO_ROOT / "skills" / "deliver" / "SKILL.md"


def line_count(text: str) -> int:
    return len(text.splitlines())


def exceeds_cap(text: str) -> bool:
    return line_count(text) > LINE_CAP


@pytest.mark.parametrize("name", CAPPED_SKILLS)
def test_r15_skill_is_at_most_150_lines(name: str) -> None:
    text = (REPO_ROOT / "skills" / name / "SKILL.md").read_text()
    assert not exceeds_cap(text), f"{name}/SKILL.md has {line_count(text)} lines"


def test_r16_line_cap_flags_an_over_long_skill() -> None:
    assert exceeds_cap("line\n" * 151)
    assert not exceeds_cap("line\n" * 150)


def test_r17_deliver_calls_repair_and_land() -> None:
    text = DELIVER.read_text()
    for verb in ("orchestra repair plan", "orchestra repair start", "orchestra repair end"):
        assert verb in text
    assert "orchestra land --phase <phase-slug> --cwd <phase-worktree>" in text
    assert "orchestra land --phase <phase-slug> --draft --cwd <phase-worktree>" in text
    assert "git branch task/" not in text and "git merge task/" not in text
    assert text.count("git worktree add") == 1
    assert "git worktree add -b phase/<phase-slug>" in text
