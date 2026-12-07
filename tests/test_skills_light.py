from __future__ import annotations

from helpers import skill_text


def test_align_writes_phase_outlines() -> None:
    text = " ".join(skill_text("align").split())
    assert "score:phase" in text
    assert "score:milestone" in text
    assert "thin" in text


def test_align_waits_until_the_user_says_go() -> None:
    assert "until the user says go" in " ".join(skill_text("align").split())


def test_align_writes_no_specification_or_design() -> None:
    text = skill_text("align")
    assert "canon create --type score:specification" not in text
    assert "canon create --type score:design" not in text
    assert "score:specification" in text
    assert "score:design" in text


def test_align_writes_no_decision_record() -> None:
    text = skill_text("align")
    assert "canon create --type score:decision" not in text
    assert "score:decision" in text


def test_plan_phase_keeps_the_plan_review_gate_unless_autonomy_skips_it() -> None:
    text = skill_text("tasks").replace("\n    ", " ")
    assert "Skip this gate at `auto-plan` and `auto-phases`" in " ".join(text.split())
    assert "Only an explicit `gated` effort without `deliver` authorization" in " ".join(
        text.split()
    )


def test_align_hands_verification_to_deliver() -> None:
    flat = " ".join(skill_text("align").split())
    assert "`deliver`" in flat
    assert "score:acceptance" in flat


def test_plan_phase_allows_a_multi_requirement_acceptance_in_a_light_phase() -> None:
    text = skill_text("tasks").replace("\n  ", " ")
    assert "one acceptance with a `requirements` array" in " ".join(text.split())
