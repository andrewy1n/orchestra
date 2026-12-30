"""align and init route work, and evidence enums stay fixed."""

from __future__ import annotations

import re

import helpers as h
import pytest
from conftest import REPO_ROOT
from skill_extraction import check_skill_text, extract_invocations

SKILLS = REPO_ROOT / "skills"


def _text(name: str) -> str:
    return h.skill_text(name)


def _normalized(text: str) -> str:
    return re.sub(r"\s+", " ", text)


@pytest.fixture()
def contract_indexes(resolved_contract):
    defs = h.record_defs_by_id(resolved_contract)
    return defs, {}


def test_align_does_not_name_score_feedback():
    text = _text("align")
    retired = ":".join(("score", "feedback"))
    assert retired not in text


def test_align_writes_milestone_and_phase_outlines_on_go():
    text = _text("align")
    invs = extract_invocations(text)
    creates = {inv["type"] for inv in invs if inv["subcommand"] == "create" and inv["type"]}
    assert "score:milestone" in creates
    assert "score:phase" in creates
    for forbidden in (
        "score:specification",
        "score:design",
        "score:acceptance",
        "score:step-review",
        "score:decision",
        "score:continuity-question",
        "score:position",
        "score:run",
    ):
        assert forbidden not in creates
    retired = ":".join(("score", "feedback"))
    assert retired not in text


def test_align_ends_with_a_readiness_summary_before_go():
    text = _text("align")
    flat = _normalized(text)
    assert "settled decisions" in flat
    assert "artifacts" in flat
    assert "assumptions" in flat
    assert "until the user says go" in flat
    assert "prototype" in flat or "diagram" in flat


@pytest.mark.parametrize("skill_name", ["align", "plan", "deliver", "close", "init"])
def test_documented_invocations_are_contract_legal(contract_indexes, skill_name):
    defs, _ = contract_indexes
    violations = check_skill_text(_text(skill_name), defs)
    assert not violations, "\n".join(violations)


def test_check_run_and_acceptance_method_enums_match_the_contract(contract_indexes):
    defs, _ = contract_indexes
    check_enum = defs["tuner:check-run"]["payload_enum"]
    assert check_enum["result"] == ["pass", "fail", "blocked", "insufficient", "skip"]
    assert check_enum["method"] == ["tdd", "check", "manual", "review"]
    assert defs["score:acceptance"]["payload_enum"]["method"] == [
        "tdd",
        "check",
        "manual",
    ]


def test_align_points_at_init_and_deliver():
    text = _text("align")
    assert "`init`" in text
    assert "`deliver`" in text
    assert "until the user says go" in text


def test_init_promotes_with_the_idea_command():
    text = _text("init")
    assert "orchestra idea promote <idea-subject> --phase <phase-slug>" in text
    assert "orchestra idea promote <idea-subject> --milestone <milestone-slug>" in text
    assert "canon supersede --type composer:idea" not in text
