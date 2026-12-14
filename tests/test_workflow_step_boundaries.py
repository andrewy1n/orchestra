"""Check that deliver and close stay separate."""

from __future__ import annotations

from conftest import REPO_ROOT
from helpers import section_text

from orchestra.conductor.briefs.render import render_skill_brief

SKILLS = REPO_ROOT / "skills"

_RETIRED_DELIVER_STEPS = (
    "Manual recovery",
    "--evidence",
    "evidence file",
    "orchestra levels poll",
    "orchestra levels collect",
    "orchestra wave start",
    "orchestra repair plan",
    "| Exit code of `",
)


def _text(name: str) -> str:
    return (SKILLS / name / "SKILL.md").read_text()


def _flat(text: str) -> str:
    return " ".join(text.split())


def test_deliver_builds_verifies_repairs_and_lands() -> None:
    rendered = _flat(render_skill_brief("deliver"))

    assert "orchestra deliver run" in rendered
    assert "first unfinished step" in rendered
    assert "Report the pull request URL" in rendered
    assert "Ready" in rendered
    assert "Draft" in rendered
    assert "blocker" in rendered
    for retired in _RETIRED_DELIVER_STEPS:
        assert retired not in rendered

    assert "score:blueprint" in rendered
    assert "score:work-item" in rendered
    assert "phase-verify" in rendered
    assert "Zero mid-execution human approvals" in rendered


def test_deliver_skips_fix_and_verify_work_items() -> None:
    text = section_text("deliver")

    assert "`fix-*`" in text
    assert "`verify-*`" in text
    assert "acceptances" in text
    assert "step-reviews" in text


def test_close_runs_from_the_primary_checkout() -> None:
    text = _text("close")

    assert "orchestra close --phase <phase-slug>" in text
    assert "primary checkout" in text
    assert "Do not write `score:position`" in text
