"""align settles the approach, and the shared sections name the live loop."""

from __future__ import annotations

from conftest import REPO_ROOT
from helpers import section_text, skill_text
from skill_extraction import extract_invocations

SKILLS = REPO_ROOT / "skills"


def _text(name: str) -> str:
    return skill_text(name)


def _kinds() -> str:
    return section_text("kinds-and-focus")


def test_align_skill_is_discoverable():
    text = _text("align")
    assert text.startswith("---\nname: align\n")
    assert "description:" in text.split("---")[1]


def test_align_hands_a_settled_phase_to_deliver():
    assert "`deliver`" in _text("align")


def test_installed_shared_briefs_name_the_live_loop() -> None:
    kinds = _kinds().lower()
    store = section_text("ensure-store").lower()
    assert "settle → plan → execute → verify" not in kinds
    assert "plan review" not in kinds
    assert "land brief" not in kinds
    assert "align → deliver → close" in kinds
    assert "orchestra check" not in store
    assert "close-batch" not in store
    assert "specification" not in store
    assert "acceptances" not in store
    assert "an acceptance id" not in store


def test_kinds_and_focus_records_no_acceptance() -> None:
    text = _kinds()
    assert "work-item + acceptance" not in text
    assert "acceptance.method" not in text
    assert "+ `acceptance`" not in text
    assert "Do not write `score:acceptance`." in text


def test_kinds_and_focus_documents_human_dismissible_clears():
    text = _kinds().lower()
    for kind in ("blocking-question", "open-question", "needs-human", "unsigned-check"):
        assert kind in text
    asserts = extract_invocations(_kinds())
    answered = [
        inv
        for inv in asserts
        if inv["subcommand"] == "update" and inv["type"] == "score:continuity-question"
    ]
    assert not answered
    assert "do not create or update that type" in text
    finding_clear = [
        inv
        for inv in asserts
        if inv["subcommand"] == "update"
        and inv["type"] == "tuner:finding"
        and inv.get("payload", {}).get("needs") == "none"
    ]
    signed = [
        inv
        for inv in asserts
        if inv["subcommand"] == "correct"
        and inv["type"] == "tuner:check-run"
        and inv.get("payload", {}).get("signed_by")
    ]
    assert finding_clear and signed


def test_align_brief_keeps_human_dismissible_needs_you_rules():
    text = _text("align")
    lower = text.lower()
    assert "human-dismissible" in lower or "needs-you" in lower
    for token in ("continuity-question", "finding", "check-run", "signed_by"):
        assert (
            token in lower or token.replace("-", " ") in lower or token.replace("_", " ") in lower
        )


def test_kinds_documents_milestone_hierarchy():
    text = _kinds()
    assert "score:milestone" in text
    assert "milestone" in text.lower()
