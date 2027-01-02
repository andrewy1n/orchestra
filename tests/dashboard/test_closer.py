from __future__ import annotations

import fcntl
from pathlib import Path

import pytest
from conductor_support import CLOSE_PHASE as PHASE
from conductor_support import FakeStates, Landed, make_landed

from dashboard.backend.server.closer import MergedPhaseCloser
from orchestra.conductor.agents.milestone_runs import DRIVER_LOCK
from orchestra.conductor.agents.telemetry import phase_deliver_dir


@pytest.fixture
def landed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Landed:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return make_landed(tmp_path, shared_repo=True)


def _closer(landed: Landed, states: FakeStates, lines: list[str]) -> MergedPhaseCloser:
    return MergedPhaseCloser(landed.project, states_for=lambda _: states, report=lines.append)


def _phase_state(landed: Landed) -> str:
    return landed.project.resolve("score:phase", PHASE)["lifecycle_state"]


def test_sweep_closes_a_merged_phase_once(landed: Landed) -> None:
    lines: list[str] = []
    states = landed.states("MERGED")
    closer = _closer(landed, states, lines)

    closer.sweep()
    closer.sweep()

    assert _phase_state(landed) == "done"
    assert not landed.phase_tree.exists()
    assert lines == [f"closed phase {PHASE}: pull request 7 merged"]
    assert states.calls == 1


def test_sweep_leaves_an_open_pull_request(landed: Landed) -> None:
    lines: list[str] = []

    _closer(landed, landed.states("OPEN"), lines).sweep()

    assert _phase_state(landed) != "done"
    assert landed.phase_tree.is_dir()
    assert lines == []


def test_sweep_leaves_a_phase_with_an_active_deliver_run(landed: Landed) -> None:
    lock = phase_deliver_dir(landed.repo, PHASE) / DRIVER_LOCK
    lock.parent.mkdir(parents=True)
    states = landed.states("MERGED")

    with lock.open("ab") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        _closer(landed, states, []).sweep()

    assert states.calls == 0
    assert landed.phase_tree.is_dir()


def test_sweep_reports_a_refusal_once(landed: Landed) -> None:
    (landed.phase_tree / "scratch.txt").write_text("x", encoding="utf-8")
    lines: list[str] = []
    closer = _closer(landed, landed.states("MERGED"), lines)

    closer.sweep()
    closer.sweep()

    assert len(lines) == 1
    assert "uncommitted" in lines[0]
