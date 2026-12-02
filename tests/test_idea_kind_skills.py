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


def _park_step() -> str:
    text = skill_text("engage")
    start = text.index("**Park**")
    end = text.index("**Start**", start)
    return _flat(text[start:end]) + " " + _flat(text[end : text.index("4. Idea input", end)])


def test_engage_park_proposes_kind():
    park = _park_step().lower()
    assert "propose a kind" in park
    assert "confirm" in park
    assert "orchestra idea --kind" in park
    assert '"kind":"<kind>"' in park.replace(" ", "")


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
