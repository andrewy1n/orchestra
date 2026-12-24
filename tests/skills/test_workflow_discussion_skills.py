"""Check the workflow discussion skills' boundaries."""

from __future__ import annotations

import helpers as h
from conftest import REPO_ROOT
from helpers import section_text
from skill_extraction import check_skill_text, extract_invocations

SKILLS = REPO_ROOT / "skills"
DEFS = h.schema_defs()


def _own(name: str) -> str:
    return (SKILLS / name / "SKILL.md").read_text()


def test_align_writes_outlines_and_not_the_old_contract_records() -> None:
    text = _own("align")
    written = {
        inv["type"]
        for inv in extract_invocations(text)
        if inv["subcommand"] in {"create", "supersede", "update", "apply"}
    }

    assert "score:phase" in written
    assert "score:milestone" in written
    assert "score:specification" not in written
    assert "score:design" not in written
    assert "score:decision" not in written


def test_plan_writes_the_plan_and_the_phase_outline_only() -> None:
    written = {
        inv["type"]
        for inv in extract_invocations(_own("plan"))
        if inv["subcommand"] in {"create", "supersede", "update", "apply"}
    }

    assert written == {"score:phase", "score:blueprint", "score:work-item"}


def test_deliver_recovery_writes_only_the_phase_outcome() -> None:
    text = _own("deliver") + section_text("deliver")
    written = {
        inv["type"]
        for inv in extract_invocations(text)
        if inv["subcommand"] in {"create", "supersede", "update", "apply"}
    }

    assert written == set()


def test_deliver_does_not_create_fix_or_verify_work_items() -> None:
    text = section_text("deliver")

    assert "Do not create `fix-*` or `verify-*` work items" in text
    assert "step-reviews" in text


def test_align_grills_before_it_writes() -> None:
    text = _own("align")
    assert "until the user says go" in text
    assert text.index("Grill") < text.index("canon create --type score:phase")


def test_canon_invocations_match_the_schema_modules() -> None:
    for name in ("align", "plan", "deliver", "close", "init"):
        violations = check_skill_text((SKILLS / name / "SKILL.md").read_text(), DEFS)
        assert not violations, "\n".join(violations)


def test_align_checks_each_milestone_phase_outline() -> None:
    from helpers import section_text

    for text in ((SKILLS / "align" / "SKILL.md").read_text(), section_text("align")):
        assert "orchestra plan check-outline <phase-slug>" in text
        assert "## Requires" in text
        assert "## Provides" in text
