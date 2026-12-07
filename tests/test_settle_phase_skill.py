"""The spec skill settles the approach before planning, and plan review gates dispatch."""

from __future__ import annotations

from conftest import REPO_ROOT
from helpers import brief_text, section_text, skill_text
from skill_extraction import extract_invocations

SKILLS = REPO_ROOT / "skills"
WRITES = {"create", "update", "supersede", "capture", "apply", "correct", "contradict"}


def _text(name: str) -> str:
    return skill_text(name)


def _kinds() -> str:
    return section_text("kinds-and-focus")


def test_align_skill_is_discoverable():
    text = _text("align")
    assert text.startswith("---\nname: align\n")
    assert "description:" in text.split("---")[1]


def test_spec_and_design_write_separate_record_types():
    spec_writes = {
        inv["type"]
        for inv in extract_invocations(brief_text("spec"))
        if inv["subcommand"] in WRITES
    }
    design_writes = {
        inv["type"]
        for inv in extract_invocations(brief_text("design"))
        if inv["subcommand"] in WRITES
    }
    assert "score:specification" in spec_writes
    assert "score:design" not in spec_writes
    assert "score:decision" not in spec_writes
    assert {"score:design", "score:decision"} <= design_writes


def test_settle_phase_promotes_idea_after_new_phase():
    text = brief_text("spec")
    lower = text.lower()
    assert "phase: new" in lower
    assert "idea: none" in lower or "`none`" in text
    invs = extract_invocations(text)
    idea_lists = [
        inv for inv in invs if inv["subcommand"] == "list" and inv["type"] == "composer:idea"
    ]
    assert len(idea_lists) == 1
    promotes = [
        inv
        for inv in invs
        if inv["subcommand"] == "supersede"
        and inv["type"] == "composer:idea"
        and (inv.get("payload") or {}).get("status") == "promoted"
    ]
    assert len(promotes) == 1
    payload = promotes[0]["payload"]
    assert payload["effort"] == "<focus>"
    assert payload["phase"] == "<phase-slug>"


def test_align_hands_a_settled_phase_to_deliver():
    assert "`deliver`" in _text("align")


def test_plan_phase_opens_a_blocking_plan_review_question():
    reviews = [
        inv
        for inv in extract_invocations(_text("tasks"))
        if inv["subcommand"] == "create" and inv["type"] == "score:continuity-question"
    ]
    # Initial plan review plus optional re-open after next:plan deltas.
    assert reviews
    for inv in reviews:
        payload = inv["payload"]
        assert payload["blocking"] is True
        assert payload["scope"].startswith("plan-review:")


def test_execute_phase_scopes_plan_review_questions_to_their_phase():
    assert "plan-review:" in _text("execute")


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


def test_skills_that_open_human_gates_document_matching_clears():
    plan = extract_invocations(_text("tasks"))
    assert any(
        inv["subcommand"] == "create" and inv["type"] == "score:continuity-question" for inv in plan
    )
    verify = extract_invocations(_text("verify"))
    assert any(
        inv["subcommand"] == "update"
        and inv["type"] == "score:continuity-question"
        and inv["transition"] == "answered"
        for inv in verify
    )
    assert any(
        inv["subcommand"] == "update"
        and inv["type"] == "tuner:finding"
        and (inv.get("payload") or {}).get("needs") == "none"
        for inv in verify
    )
    assert any(
        inv["subcommand"] == "correct"
        and inv["type"] == "tuner:check-run"
        and (inv.get("payload") or {}).get("signed_by")
        for inv in verify
    )
    execute = extract_invocations(_text("execute"))
    assert any(
        inv["subcommand"] == "update"
        and inv["type"] == "score:continuity-question"
        and inv["transition"] == "answered"
        for inv in execute
    )


def test_kinds_documents_milestone_hierarchy():
    text = _kinds()
    assert "score:milestone" in text
    assert "milestone" in text.lower()
