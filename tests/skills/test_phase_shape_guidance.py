from __future__ import annotations

import re

import pytest
from conftest import REPO_ROOT

from orchestra.conductor.briefs.render import render_skill_brief
from orchestra.score.planning.templates import blueprint_brief, phase_outline_brief


def _skill(name: str) -> str:
    return (REPO_ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8")


def test_phase_outline_brief_states_the_shape_rules() -> None:
    brief = phase_outline_brief()

    assert (
        "A milestone is one outcome, a phase is one proof and a work item is the context of one agent"
        in brief
    )
    assert "one major risk" in brief
    assert "1,000 to 3,000 changed lines" in brief
    assert "foundation phase" in brief
    assert "shared types, config and API" in brief
    assert "## Shape" in brief


def _split_texts() -> list[tuple[str, str]]:
    return [
        ("outline brief", phase_outline_brief()),
        ("align brief", render_skill_brief("align")),
        ("plan brief", render_skill_brief("plan")),
        ("align skill", _skill("align")),
        ("workflow doc", (REPO_ROOT / "docs/workflow.md").read_text(encoding="utf-8")),
    ]


@pytest.mark.parametrize(("name", "text"), _split_texts())
def test_work_splits_only_for_parallel_parts_or_a_risky_part_first(name: str, text: str) -> None:
    flat = re.sub(r"\s+", " ", text)

    assert "can run in parallel, or" in flat, name
    assert "a risky part must be proven first" in flat, name
    assert "not a reason to split" in flat, name
    assert "Split a phase only for more than one major risk" not in flat, name


def test_align_brief_and_skill_show_the_graph_and_longest_chain() -> None:
    rendered = render_skill_brief("align")
    skill = _skill("align")

    for text in (rendered, skill):
        assert "phase graph" in text
        assert "longest chain" in text
        assert "before the user says go" in text.lower() or "Before the user says go" in text


def test_blueprint_brief_states_the_state_table_rules_and_questions() -> None:
    brief = blueprint_brief()

    assert "### States and failures" in brief
    assert "state table" in brief
    assert (
        "A risky cell is a cell for an interrupted, cancelled, retried, resumed, stale or "
        "invalid state that the phase must handle" in brief
    )
    assert "which callers see a new error" in brief
    assert "protected guard list" in brief
    assert "- Keep `<id>`: <reason>" in brief


def test_plan_skill_states_the_planning_questions_and_shape_rules() -> None:
    skill = _skill("plan")

    assert "### States and failures" in skill
    assert "interrupted, cancelled, retried, resumed, stale or invalid state" in skill
    assert "protected guard list" in skill
    assert "- Keep `<id>`: <reason>" in skill
    assert "1,000 to 3,000" in skill
    assert "foundation phase" in skill


def test_plan_brief_contains_both_templates_and_version_4_guidance() -> None:
    brief = render_skill_brief("plan")

    assert "Version 4 requires `### States and failures`" in brief
    assert "### States and failures" in brief
    assert "write a state table" in brief.lower()
    assert "## Shape" in brief
