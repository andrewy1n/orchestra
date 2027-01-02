from __future__ import annotations

import io
from pathlib import Path

import pytest
from deliver_run_support import FakeClock, FakeRunner
from deliver_support import EFFORT, LANDING, PHASE, PHASE_BODY

from orchestra.canon.project import Project
from orchestra.canon.workspace import Workspace
from orchestra.score.lookups import current_phases
from orchestra.score.planning.phase import read_phase
from orchestra.stage.deliver import milestone, milestone_schedule
from orchestra.stage.deliver.phase_gate import MilestoneResult
from orchestra.views.cli import architecture_context, render_brief
from tests.deliver.test_milestone_loop import (
    SECOND,
    SLUG,
    MilestonePulls,
    world,
)


def add_phase(
    project: Project,
    slug: str,
    ordinal: int,
    *,
    requires: tuple[str, ...] = (),
) -> None:
    required = "\n".join(f"- `{name}`: API" for name in requires) or "none"
    body = (
        f"{PHASE_BODY}\n\n## Requires\n\n{required}\n\n## Provides\n\nnone\n\n"
        + LANDING.replace("phase/ph", f"phase/{slug}")
    )
    project.create(
        record_type="score:phase",
        subject=slug,
        payload={"title": slug, "ordinal": ordinal, "effort": EFFORT, "milestone": SLUG},
        body=body,
    )


def test_longest_chain_prefers_length_then_lower_ordinals(tmp_path: Path) -> None:
    project, _, _ = world(tmp_path, second=True)
    second = project.resolve("score:phase", SECOND)
    project.supersede(
        second["id"],
        body=(second.get("body") or "").replace(
            "## Requires\n\nnone", f"## Requires\n\n- `{PHASE}`: API"
        ),
    )
    add_phase(project, "third", 3, requires=(SECOND,))
    add_phase(project, "fourth", 4, requires=(SECOND,))
    add_phase(project, "fifth", 5, requires=("third",))
    phases = [read_phase(record) for record in current_phases(project.records()).values()]
    assert milestone_schedule.longest_chain(phases) == (PHASE, SECOND, "third", "fifth")
    add_phase(project, "sixth", 6, requires=(PHASE,))
    phases = [read_phase(record) for record in current_phases(project.records()).values()]
    assert milestone_schedule.longest_chain(phases) == (PHASE, SECOND, "third", "fifth")


def test_longest_chain_breaks_a_tie_with_the_lower_ordinal(tmp_path: Path) -> None:
    project, _, _ = world(tmp_path)
    add_phase(project, "alpha", 2, requires=(PHASE,))
    add_phase(project, "beta", 3, requires=(PHASE,))
    phases = [read_phase(record) for record in current_phases(project.records()).values()]
    assert milestone_schedule.longest_chain(phases) == (PHASE, "alpha")


def test_schedule_log_round_trips_and_names_a_bad_path(tmp_path: Path) -> None:
    log = tmp_path / "schedule.jsonl"
    schedule = milestone_schedule.ScheduleLog(log)
    schedule.became_active("a", 2, 1, 10.0)
    schedule.ended("a", 2, 0, 1.25, 11.0)
    schedule.became_active("b", 2, 1, 12.0)
    schedule.ended("b", 2, 0, 0.0, 13.0)
    entries = milestone_schedule.read_log(log)
    assert [entry["event"] for entry in entries] == ["active", "end", "active", "end"]
    assert entries[1]["file_wait_s"] == 1.25
    summary = milestone_schedule.summary_from_log(log)
    assert (summary.parallel, summary.peak_active) == (2, 1)
    assert summary.file_waits == {"a": 1.25, "b": 0.0}
    log.write_text('{"event":"active"}\nnot json\n', encoding="utf-8")
    with pytest.raises(ValueError, match=str(log)):
        milestone_schedule.summary_from_log(log)


def test_result_json_has_schedule_fields() -> None:
    result = MilestoneResult(
        "stopped",
        "plan-refused",
        "a",
        "a requires b",
        parallel=3,
        peak_active=2,
        longest_chain=("a", "b"),
        file_waits={"a": 0.5},
        stops=({"reason": "plan-refused", "phase": "a", "detail": "x"},),
    )
    payload = result.to_json("run", 1.0)
    assert payload["parallel"] == 3
    assert payload["peak_active"] == 2
    assert payload["longest_chain"] == ["a", "b"]
    assert payload["file_waits"] == {"a": 0.5}
    assert payload["stops"] == [{"reason": "plan-refused", "phase": "a", "detail": "x"}]


def test_unplanned_milestone_phase_that_requires_a_pending_phase_is_refused(
    tmp_path: Path,
) -> None:
    project, repo, origin = world(tmp_path)
    project.create(
        record_type="score:milestone",
        subject="other",
        payload={"title": "Other", "ordinal": 2, "effort": EFFORT},
        body="## Goal\n\nOther.\n\n## Exit criteria\n\n- It ships.\n",
    )
    project.create(
        record_type="score:phase",
        subject="external",
        payload={"title": "External", "ordinal": 0, "effort": EFFORT, "milestone": "other"},
        body=f"{PHASE_BODY}\n\n## Requires\n\nnone\n\n## Provides\n\nAPI\n\n"
        + LANDING.replace("phase/ph", "phase/external"),
    )
    phase = project.resolve("score:phase", PHASE)
    project.supersede(
        phase["id"],
        body=f"{PHASE_BODY}\n\n## Requires\n\n- `external`: API\n\n"
        f"## Provides\n\nnone\n\n{LANDING}",
    )
    clock = FakeClock()
    result = milestone.run(
        Workspace(repo),
        repo,
        SLUG,
        cwd=repo,
        stream=io.StringIO(),
        render_brief=render_brief,
        architecture_context=architecture_context,
        adapter_for=lambda spec: FakeRunner(),
        client_for=lambda root: MilestonePulls(repo, origin),
        clock=clock.time,
        sleep=clock.sleep,
        parallel=2,
    )
    assert result.result == "stopped"
    assert result.reason == "plan-refused"
    assert PHASE in result.detail and "external" in result.detail
