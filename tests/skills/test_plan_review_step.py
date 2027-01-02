"""The plan skill and the plan brief tell the parent session to run the plan review once."""

from __future__ import annotations

import re

import pytest
from conftest import REPO_ROOT
from helpers import section_text

from orchestra.conductor.briefs.render import render_skill_brief

_SKILL = (REPO_ROOT / "skills/plan/SKILL.md").read_text(encoding="utf-8")


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _texts() -> list[tuple[str, str]]:
    return [("skill", _flat(_SKILL)), ("brief", _flat(section_text("plan")))]


def _proof_texts() -> list[tuple[str, str]]:
    return [("skill", _flat(_SKILL)), ("brief", _flat(render_skill_brief("plan")))]


@pytest.mark.parametrize(("name", "flat"), _texts())
def test_the_review_runs_once_after_the_check_passes(name: str, flat: str) -> None:
    first_check = flat.index("orchestra blueprint check --phase <phase-slug>")
    review = flat.index("orchestra plan review <phase-slug>")

    assert first_check < review, name
    assert flat.count("orchestra plan review <phase-slug>") == 1, name
    assert "once" in flat


@pytest.mark.parametrize(("name", "flat"), _texts())
def test_each_proven_gap_is_corrected_and_the_check_runs_again(name: str, flat: str) -> None:
    assert "Correct each gap that the code or a record proves" in flat, name
    assert "run `orchestra blueprint check --phase <phase-slug>` again" in flat, name


@pytest.mark.parametrize(("name", "flat"), _texts())
def test_the_review_does_not_block_deliver_or_stop_the_plan(name: str, flat: str) -> None:
    assert "does not block `deliver`" in flat, name
    assert "review run fails" in flat, name
    assert "the plan does not stop" in flat.lower(), name


@pytest.mark.parametrize(("name", "flat"), _texts())
def test_the_summary_lists_the_gaps_that_were_not_corrected(name: str, flat: str) -> None:
    assert "review gaps that you did not correct" in flat, name


@pytest.mark.parametrize(("name", "flat"), _proof_texts())
def test_the_skill_names_the_three_proof_forms_and_test_paths(name: str, flat: str) -> None:
    assert "test file matching `[verification] test_paths`" in flat, name
    assert "a check ID from `[checks]`" in flat, name
    assert "a backticked command whose program a configured check uses" in flat, name


def test_the_skill_stays_within_the_line_cap() -> None:
    assert len(_SKILL.splitlines()) <= 150
