"""Contract tests for idea kind in engage and triage-ideas."""

from __future__ import annotations

import re

from helpers import skill_text

LABEL_DEFINITIONS = {
    "performance": "speed, size, or resource use",
    "refactor": "changes structure, not behavior",
    "tooling": "CI, lint, build, or dev scripts",
    "security": "a vulnerability, hardening, or an audit",
    "docs": "written documentation only",
}


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def test_align_grills_with_domain_probes_and_waits_for_go():
    text = _flat(skill_text("align")).lower()
    for probe in ("ui", "api-data", "guard-security", "refactor"):
        assert f"`{probe}`" in text
    assert "until the user says go" in text
    assert "score:milestone" in text
    assert "score:phase" in text


def test_triage_lists_only_ideas_without_an_area():
    text = _flat(skill_text("triage-ideas"))
    assert "keep those with no derived area." in text
    description = text.split("---")[1]
    assert "kind" not in description
    assert "no kind" in text.lower()


def test_triage_offers_set_labels_without_a_kind():
    text = skill_text("triage-ideas")
    assert "set labels" in text
    assert "set kind" not in text
    assert "canon supersede --type composer:idea" in _flat(text)
    flat = _flat(text).replace(" ", "")
    assert '--payload\'{"labels":["<label>"]}\'' in flat
    assert '"kind"' not in flat


def test_maintain_opens_ideas_with_no_kind():
    text = _flat(skill_text("maintain"))
    assert 'orchestra idea open "<idea title>"' in text
    assert "It needs no kind." in text
    assert '"kind"' not in text


def test_align_writes_problem_and_success_then_promotes_with_the_command():
    text = _flat(skill_text("align"))
    assert "write its missing `## Problem` and `## Success` text with the user" in text
    assert "orchestra idea promote <idea-subject> --phase <phase-slug>" in text
    assert "orchestra idea promote <idea-subject> --milestone <milestone-slug>" in text
    assert "canon supersede --type composer:idea" in text
    assert text.index("score:phase") < text.index("orchestra idea promote")


def test_plan_reads_the_origin_ideas_and_pins_their_research():
    text = _flat(skill_text("plan"))
    assert "origin idea" in text
    assert "whose `phase` is the phase or whose `milestone` is its milestone" in text
    assert "Pin the same revisions in the blueprint `artifact_pins`" in text


def test_triage_shows_label_definitions():
    text = _flat(skill_text("triage-ideas"))
    for label, definition in LABEL_DEFINITIONS.items():
        assert f"`{label}`" in text
        assert definition in text


def test_triage_routes_flaky_tests_to_repairs() -> None:
    assert "orchestra repair open" in skill_text("triage-ideas")
