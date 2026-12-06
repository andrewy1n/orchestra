"""Contract tests for idea kind in engage, triage-ideas, and the tasks brief."""

from __future__ import annotations

import re

from conftest import REPO_ROOT
from helpers import skill_text

TASKS_PROCESS = REPO_ROOT / "orchestra" / "conductor" / "briefs" / "sections" / "tasks-process.md"
LABEL_DEFINITIONS = {
    "performance": "speed, size, or resource use",
    "flake": "a nondeterministic failure",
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


def test_triage_lists_ideas_without_area_or_kind():
    text = _flat(skill_text("triage-ideas"))
    assert "no derived area or no `kind`" in text
    description = text.split("---")[1]
    assert "kind" in description


def test_triage_offers_set_kind_and_labels():
    text = skill_text("triage-ideas")
    assert "set kind and labels" in text
    assert "canon supersede --type composer:idea" in _flat(text)
    assert '"kind":"<kind>","labels":[' in _flat(text).replace(" ", "")


def test_triage_shows_label_definitions():
    text = _flat(skill_text("triage-ideas"))
    for label, definition in LABEL_DEFINITIONS.items():
        assert f"`{label}`" in text
        assert definition in text


def test_tasks_brief_defaults_work_item_kind_from_idea():
    text = _flat(TASKS_PROCESS.read_text())
    assert "promoted idea" in text
    assert "default work-item `kind`" in text
    assert "effort `kind` is not changed" in text
