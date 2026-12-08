from __future__ import annotations

import sys

from conftest import REPO_ROOT
from dashboard_progress_support import assessed, phase_row

sys.path.insert(0, str(REPO_ROOT))
from dashboard.backend.progress import build_progress

STAGE_IDS = ["plan", "build", "verify", "land", "merge", "close"]


def test_full_phase_surface_lists_all_six_stages() -> None:
    assert [state.stage for state in assessed("full").stages] == STAGE_IDS


def test_full_phase_card_shows_all_six_stages() -> None:
    card = build_progress(phase_row("full", "verifying"), [], [])

    assert [stage.id for stage in card.stages] == STAGE_IDS
