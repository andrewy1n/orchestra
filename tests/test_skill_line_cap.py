from __future__ import annotations

import pytest
from conftest import REPO_ROOT
from helpers import section_text

LINE_CAP = 150
CAPPED_SKILLS = (
    "align",
    "plan",
    "deliver",
    "close",
)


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


def test_r17_deliver_brief_points_at_deliver_run() -> None:
    text = section_text("deliver")
    assert "orchestra deliver run <phase-slug>" in text
    assert "first unfinished step" in text
    assert "Ready" in text
    assert "Draft" in text
    assert "blocker" in text
    for retired in (
        "orchestra repair plan",
        "orchestra repair start",
        "orchestra repair end",
        "orchestra land --phase",
        "git worktree add",
        "git branch task/",
        "git merge task/",
        "| Exit code of `",
        "--evidence",
    ):
        assert retired not in text
