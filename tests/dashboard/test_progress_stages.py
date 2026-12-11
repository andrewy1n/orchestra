"""Tests for the shared stage list on the hub card and the phase page (R3)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from conftest import REPO_ROOT, git
from dashboard_progress_support import (
    PhaseProgress,
    assessed,
    landed_facts_on_branch,
    phase_row,
)
from test_review_stage import EFFORT, _project_with_phases

sys.path.insert(0, str(REPO_ROOT))
from dashboard.backend.progress import build_progress
from dashboard.backend.server import service
from orchestra.views.read import stages

STAGE_IDS = ["plan", "build", "verify", "land", "merge", "close"]


def _states(progress: PhaseProgress) -> dict[str, str]:
    return {state.stage: state.status for state in progress.stages}


def test_light_phase_lists_every_stage() -> None:
    assert [state.stage for state in assessed("light", "verifying").stages] == STAGE_IDS


def test_light_phase_keeps_the_assessed_status_of_each_stage() -> None:
    progress = assessed("light", "verifying")

    assert _states(progress) == {
        "plan": "done",
        "build": "done",
        "verify": "current",
        "land": "pending",
        "merge": "pending",
        "close": "pending",
    }
    assert (progress.current, progress.reason) == ("verify", "reviewer")


def test_light_phase_with_an_open_spec_stays_at_plan_with_its_reason() -> None:
    progress = assessed("light")

    assert _states(progress)["plan"] == "current"
    assert (progress.current, progress.reason) == ("plan", "spec review is missing")


def test_light_phase_with_a_gate_on_the_open_spec_marks_plan_blocked() -> None:
    progress = assessed("light", "gated")

    assert _states(progress)["plan"] == "blocked"
    assert progress.blocked_by == ("needs-a-human",)


def test_light_phase_never_marks_close_done_after_an_unknown_merge() -> None:
    states = _states(assessed("light", "landed"))

    assert states["land"] == "done"
    assert states["merge"] == "unknown"
    assert states["close"] == "pending"


def test_light_phase_card_shows_every_stage() -> None:
    card = build_progress(phase_row("light", "verifying"), [], [])

    assert [stage.id for stage in card.stages] == STAGE_IDS


def test_light_phase_card_carries_the_current_stage_and_reason() -> None:
    card = build_progress(phase_row("light", "verifying"), [], [])

    assert (card.current, card.reason) == ("verify", "reviewer")


def test_light_phase_card_reports_an_unmerged_branch_as_waiting() -> None:
    card = build_progress(phase_row("light", "unmerged"), [], [])

    assert card.reason == "awaiting-merge"
    assert card.blockers.items == ()


@pytest.fixture()
def light_reader(tmp_path: Path) -> service.Reader:
    project, _ = _project_with_phases(tmp_path, "p")
    return service.Reader(project)


def test_light_phase_hub_card_shows_plan_as_current_while_it_has_no_work(
    light_reader: service.Reader,
) -> None:
    hub = light_reader.hub()
    card = next(item for item in hub.active_phases if item.subject == "p")

    assert card.progress is not None
    assert [stage.id for stage in card.progress.stages] == STAGE_IDS
    assert card.progress.stages[0].state == "current"
    assert card.step == "plan"


def test_light_phase_page_stage_is_the_current_stage_with_its_reason(
    light_reader: service.Reader,
) -> None:
    evidence = light_reader.phase(EFFORT, "p").detail.evidence

    assert evidence is not None
    assert evidence.stage == "plan"
    assert evidence.stage_reason == "tasks review requires work-items"


def test_light_phase_merge_reason_follows_a_branch_merge_made_outside_the_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _ = _project_with_phases(tmp_path, "p")
    root = project.project_root
    monkeypatch.setattr(stages, "phase_facts", landed_facts_on_branch(root))
    reader = service.Reader(project)

    def reasons() -> tuple[str, str]:
        card = next(item for item in reader.hub().active_phases if item.subject == "p")
        evidence = reader.phase(EFFORT, "p").detail.evidence
        assert card.progress is not None and evidence is not None
        return card.progress.reason, evidence.stage_reason

    assert reasons() == ("awaiting-merge", "awaiting-merge")
    token = reader.cache.token_only()

    git(root, "merge", "-q", "phase/p")

    assert reader.cache.token_only() == token
    assert reasons() == ("ready-to-close", "ready-to-close")
