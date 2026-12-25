from __future__ import annotations

import json
import sys
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

pytest.importorskip("fastapi")
from conftest import REPO_ROOT
from fastapi.testclient import TestClient

sys.path.insert(0, str(REPO_ROOT))
from dashboard.backend.hub import WORK_NEXT_LIMIT, HubItem, build_hub
from dashboard.backend.progress import Progress
from dashboard.backend.server.app import create_app
from orchestra.canon.project import open_store
from orchestra.conductor.phases.progress.phase_progress import STAGES, PhaseProgress, StageState
from orchestra.conductor.phases.progress.phase_progress import Stage as StageId
from orchestra.views.read.phase import PhaseEvidence, PhaseRow
from orchestra.views.read.snapshot import BacklogItem, EffortView, NeedsYouItem, Snapshot
from orchestra.views.read.task import TaskRow

NOW = datetime(2026, 1, 10, 12, 0, tzinfo=timezone.utc)


def _progress(current: StageId | None) -> PhaseProgress:
    position = len(STAGES) if current is None else STAGES.index(current)
    return PhaseProgress(
        tuple(
            StageState(stage, "done" if i < position else "current" if i == position else "pending")
            for i, stage in enumerate(STAGES)
        ),
        current,
        "",
        (),
    )


def _phase(
    subject: str,
    *,
    state: str = "in_progress",
    running: bool = False,
    age: timedelta = timedelta(hours=2),
    done: int = 1,
    total: int = 2,
    current: StageId | None = "build",
) -> PhaseRow:
    return PhaseRow(
        subject=subject,
        title=f"Title {subject}",
        ordinal=1,
        state=state,
        done=done,
        total=total,
        evidence=PhaseEvidence(
            phase=subject,
            weight="full",
            requirements=(),
            stage="build",
            integration=None,
            release_ready=False,
            decisions=(),
            non_goals="",
        ),
        in_progress=("t",) if running else (),
        updated_at=NOW - age,
        progress=_progress(current),
    )


def _task(phase: str, name: str, status: str) -> TaskRow:
    return TaskRow(
        id=f"id-{phase}-{name}",
        subject=name,
        title=name,
        phase=phase,
        assignee="",
        wave=1,
        status=status,
    )


def _effort(
    name: str,
    phases: list[PhaseRow],
    *,
    dormant: bool = False,
    needs: int = 0,
    ideas: int = 0,
) -> EffortView:
    tasks = [
        _task(phase.subject, name, status)
        for phase in phases
        for name, status in (("a", "done"), ("b", "running" if phase.in_progress else "planned"))
    ]
    return EffortView(
        effort=name,
        goal="",
        phases=phases,
        tasks=tasks,
        needs_you=[
            NeedsYouItem(
                kind="blueprint-review",
                id=f"{name}-n{i}",
                effort=name,
                title=f"Criteria {i}",
                text=f"Q{i}",
                prompt="Run `plan p1`.",
                href="#/ideas",
                updated_at=NOW - timedelta(days=1, minutes=i),
            )
            for i in range(needs)
        ],
        backlog=[
            BacklogItem(
                id=f"{name}-i{i}",
                subject=f"{name}-i{i}",
                effort=name,
                text=f"Idea {i}",
                kind="deliver",
                labels=(),
                area="",
                state="open",
                status="open",
                updated_at=NOW - timedelta(days=2, minutes=i),
            )
            for i in range(ideas)
        ],
        status="dormant" if dormant else "live",
    )


def _snapshot(*efforts: EffortView) -> Snapshot:
    return Snapshot(efforts=list(efforts), token="t", generated_at=NOW)


def _hub(snap: Snapshot):
    return build_hub(snap, NOW)


def _subjects(items: list[HubItem]) -> list[str]:
    return [item.subject for item in items]


def test_r2_one_card_per_in_progress_phase_of_each_active_effort() -> None:
    snap = _snapshot(
        _effort("alpha", [_phase("a1"), _phase("a2"), _phase("a3", state="planned")]),
        _effort("beta", [_phase("b1"), _phase("b2", state="done")]),
        _effort("old", [_phase("o1", state="done")]),
        _effort("sleepy", [_phase("s1")], dormant=True),
    )
    hub = _hub(snap)
    assert sorted(_subjects(hub.active_phases)) == ["a1", "a2", "b1"]


def test_r2_each_card_carries_a_progress_object() -> None:
    snap = _snapshot(
        _effort("alpha", [_phase("a1", current=None)]),
        _effort("beta", [_phase("b1")]),
    )
    hub = _hub(snap)
    assert len(hub.active_phases) == 2
    for card in hub.active_phases:
        progress = card.progress
        assert isinstance(progress, Progress)
        assert progress.weight == "full"
        assert [stage.id for stage in progress.stages] == list(STAGES)
        assert progress.tasks.done == 1
        assert progress.tasks.total == 2
        assert hasattr(progress, "requirements")
        assert hasattr(progress, "repairs")
        assert progress.blockers.text
    by_subject = {
        card.subject: card.progress for card in hub.active_phases if card.progress is not None
    }
    assert {s.state for s in by_subject["a1"].stages} == {"done"}
    b1_states = {s.id: s.state for s in by_subject["b1"].stages}
    assert b1_states["plan"] == "done"
    assert b1_states["build"] == "current"
    assert b1_states["verify"] == "pending"
    assert by_subject["b1"].current == "build"


def test_r2_no_card_for_finished_dormant_or_not_in_progress() -> None:
    snap = _snapshot(
        _effort("old", [_phase("o1", state="done")]),
        _effort("sleepy", [_phase("s1")], dormant=True),
        _effort("alpha", [_phase("a1", state="planned")]),
    )
    assert _hub(snap).active_phases == []


def test_r3_running_phase_first_then_most_recent_write() -> None:
    snap = _snapshot(
        _effort(
            "alpha",
            [
                _phase("old", age=timedelta(days=4)),
                _phase("new", age=timedelta(minutes=10)),
                _phase("busy", running=True, age=timedelta(days=9)),
            ],
        ),
        _effort("beta", [_phase("mid", age=timedelta(hours=3))]),
    )
    assert _subjects(_hub(snap).active_phases) == ["busy", "new", "mid", "old"]


def test_r3_ties_are_stable_by_effort_then_subject() -> None:
    same = timedelta(hours=1)
    snap = _snapshot(
        _effort("beta", [_phase("b", age=same)]),
        _effort("alpha", [_phase("z", age=same), _phase("a", age=same)]),
    )
    first = [(c.effort, c.subject) for c in _hub(snap).active_phases]
    second = [(c.effort, c.subject) for c in _hub(snap).active_phases]
    assert first == second == [("alpha", "a"), ("alpha", "z"), ("beta", "b")]


def test_r13_work_next_excludes_every_phase_with_a_card() -> None:
    snap = _snapshot(
        _effort("alpha", [_phase("a1"), _phase("a2", running=True)], needs=2, ideas=2),
        _effort("beta", [_phase("b1")], needs=1),
    )
    hub = _hub(snap)
    card_slugs = set(_subjects(hub.active_phases))
    assert card_slugs == {"a1", "a2", "b1"}
    assert {item.kind for item in hub.work_next} == {"blueprint-review"}


def test_r13_work_next_still_fills_its_limit_after_filtering() -> None:
    phases = [_phase(f"p{i}", age=timedelta(minutes=i + 1)) for i in range(4)]
    snap = _snapshot(_effort("alpha", phases, needs=6, ideas=4))
    hub = _hub(snap)
    assert len(hub.work_next) == WORK_NEXT_LIMIT
    assert {item.kind for item in hub.work_next} == {"blueprint-review"}


def test_r2_hub_endpoint_serialises_the_progress_object(store, cli) -> None:
    def create(kind: str, subject: str, payload: dict, body: str) -> None:
        result = cli(
            "create", "--type", kind, "--subject", subject,
            "--payload", json.dumps(payload), "--body", body,
        )  # fmt: skip
        assert result.returncode == 0, result.stdout + result.stderr

    create("score:effort", "alpha", {"goal": "ship alpha", "kind": "deliver"}, "g\n")
    create(
        "score:phase",
        "card-phase",
        {"title": "Card phase", "ordinal": 1, "effort": "alpha"},
        "## Problem\n\nT.\n\n## Approach\n\nT.\n\n## Exit criteria\n\nT.\n",
    )
    result = cli("update", "--type", "score:phase", "--subject", "card-phase",
                 "--transition", "in_progress")  # fmt: skip
    assert result.returncode == 0, result.stdout + result.stderr
    create(
        "score:work-item",
        "task-one",
        {"title": "t", "phase": "card-phase", "kind": "deliver", "assignee": "",
         "effort": "alpha", "attempts": 0, "estimate_minutes": 0},
        "## Description\n\nT.\n",
    )  # fmt: skip

    client = TestClient(create_app(open_store(store)), raise_server_exceptions=False)
    response = client.get("/api/hub")
    assert response.status_code == 200, response.text
    body = response.json()
    cards = [c for c in body["active_phases"] if c["subject"] == "card-phase"]
    assert len(cards) == 1, body
    progress = cards[0]["progress"]
    assert set(progress) >= {
        "weight",
        "current",
        "reason",
        "stages",
        "tasks",
        "requirements",
        "repairs",
        "blockers",
    }
    assert progress["tasks"]["total"] == 1
    assert {"id", "state"} <= set(progress["stages"][0])
    assert {"shown", "more", "text"} <= set(progress["blockers"])
    assert "card-phase" not in [i["subject"] for i in body["work_next"]]


def test_hub_preview_orders_live_tasks_by_wave_and_carries_the_effort() -> None:
    phase = replace(_phase("p"), body="## Problem\n\nCards hide detail.\n\n## Approach\n\nShow it.")
    effort = replace(
        _effort("e", [phase]),
        goal="Ship",
        phases_done=2,
        phases_total=3,
        tasks=[
            replace(_task("p", "late", "waiting"), wave=2),
            _task("p", "early", "done"),
            _task("p", "gone", "withdrawn"),
            _task("other", "elsewhere", "done"),
        ],
    )

    [card] = _hub(_snapshot(effort)).active_phases

    preview = card.preview
    assert (preview.goal, preview.phases_done, preview.phases_total) == ("Ship", 2, 3)
    assert preview.problem == "Cards hide detail."
    assert [task.subject for task in preview.tasks] == ["early", "late"]
