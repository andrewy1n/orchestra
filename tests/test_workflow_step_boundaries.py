"""Check that deliver and close stay separate."""

from __future__ import annotations

from conftest import REPO_ROOT
from helpers import section_text

SKILLS = REPO_ROOT / "skills"


def _text(name: str) -> str:
    return (SKILLS / name / "SKILL.md").read_text()


def test_deliver_builds_verifies_repairs_and_lands() -> None:
    text = _text("deliver") + section_text("deliver")

    assert "score:blueprint" in text
    assert "score:work-item" in text
    assert "phase-verify" in text
    assert "orchestra repair plan" in text
    assert "orchestra repair start" in text
    assert "orchestra repair end" in text
    assert "orchestra land --phase" in text
    assert "Zero mid-execution human approvals" in text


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
