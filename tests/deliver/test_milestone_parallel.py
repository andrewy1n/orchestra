from __future__ import annotations

import io
import itertools
import time
from collections.abc import Callable
from pathlib import Path
from threading import Barrier, Lock

import pytest
from deliver_run_support import Call, FakeClock, FakeRunner
from deliver_support import EFFORT, LANDING, PHASE, PHASE_BODY, git

from orchestra.canon.project import Project
from orchestra.canon.workspace import Workspace
from orchestra.conductor.agents import AgentResult
from orchestra.stage.deliver import milestone
from orchestra.stage.deliver.routing import NO_FLAGS
from orchestra.stage.deliver.sync import SyncResult
from orchestra.views.cli import architecture_context, render_brief
from tests.deliver.test_milestone_loop import (
    SECOND,
    SLUG,
    MilestonePulls,
    install_evidence,
    runner,
    world,
)
from tests.stage.test_plan_write import PASS, reply


def add_phase(
    project: Project,
    slug: str,
    ordinal: int,
    *,
    requires: tuple[str, ...] = (),
    files: tuple[str, ...] = (),
) -> None:
    required = "\n".join(f"- `{name}`: API" for name in requires) or "none"
    shape = ""
    if files:
        shape = "\n\n## Shape\n\n- Risk: one risk\n- Size: 1500\n- Files: " + " ".join(
            f"`{path}`" for path in files
        )
    body = (
        f"{PHASE_BODY}\n\n## Requires\n\n{required}\n\n## Provides\n\nnone\n\n"
        + LANDING.replace("phase/ph", f"phase/{slug}")
        + shape
    )
    project.create(
        record_type="score:phase",
        subject=slug,
        payload={"title": slug, "ordinal": ordinal, "effort": EFFORT, "milestone": SLUG},
        body=body,
    )


def set_shape(project: Project, slug: str, files: tuple[str, ...]) -> None:
    record = project.resolve("score:phase", slug)
    body = (
        (record.get("body") or "").rstrip()
        + "\n\n## Shape\n\n- Risk: one risk\n- Size: 1500\n- Files: "
        + " ".join(f"`{path}`" for path in files)
    )
    project.supersede(record["id"], body=body)


def plan_slug(call: Call) -> str:
    return call.prompt.splitlines()[0].split()[3]


def parallel_runner(
    on_plan: Callable[[Call], str | AgentResult | None] | None = None,
    on_build: Callable[[Call], None] | None = None,
) -> FakeRunner:
    base = runner()
    normal = base.behave
    counter = itertools.count(1)
    lock = Lock()

    def answer(call: Call) -> str | AgentResult | None:
        if call.role == "plan":
            if on_plan is not None and (answer_text := on_plan(call)) is not None:
                return answer_text
            with lock:
                number = next(counter)
            return reply().replace('"slug": "task"', f'"slug": "task-{number}"')
        if call.role == "review" and call.cwd.name == "tree":
            return PASS
        if on_build is not None and call.role == "build":
            on_build(call)
        return normal(call)

    base.behave = answer
    return base


def drive(
    repo: Path,
    client: MilestonePulls,
    adapter: FakeRunner,
    *,
    parallel: int = 2,
    may_start_phase: Callable[[], bool] = lambda: True,
    sleep: Callable[[float], None] | None = None,
    clock: Callable[[], float] | None = None,
) -> milestone.MilestoneResult:
    fake = FakeClock()
    return milestone.run(
        Workspace(repo),
        repo,
        SLUG,
        cwd=repo,
        stream=io.StringIO(),
        render_brief=render_brief,
        architecture_context=architecture_context,
        adapter_for=lambda spec: adapter,
        client_for=lambda root: client,
        clock=clock or fake.time,
        sleep=sleep or fake.sleep,
        flags=NO_FLAGS,
        parallel=parallel,
        may_start_phase=may_start_phase,
    )


def test_parallel_runs_two_ready_phases_and_closes_the_milestone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, repo, origin = world(tmp_path, second=True)
    client = MilestonePulls(repo, origin)
    install_evidence(monkeypatch, client)
    adapter = parallel_runner()
    result = drive(repo, client, adapter)
    assert result.result == "ready", result
    assert result.parallel == 2
    assert result.peak_active == 2
    assert result.stops == ()
    assert len(result.longest_chain) == 1
    schedule = (milestone.directory(repo, SLUG) / "schedule.jsonl").read_text().splitlines()
    assert len(schedule) == 4
    assert len(client.pulls) == 3
    assert "## Schedule" in client.pulls["milestone/launch"].body


def test_limit_one_keeps_event_order_and_no_schedule_section(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, repo, origin = world(tmp_path, second=True)
    client = MilestonePulls(repo, origin)
    install_evidence(monkeypatch, client)
    adapter = parallel_runner()
    result = drive(repo, client, adapter, parallel=1)
    assert result.result == "ready", result
    assert result.parallel == 1
    assert result.peak_active == 1
    assert "## Schedule" not in client.pulls["milestone/launch"].body
    events = (milestone.directory(repo, SLUG) / "run.log").read_text().splitlines()
    assert events[0] == f"{SLUG}: setup"
    assert events[1] == f"{SLUG}: close check"
    assert events[2] == f"{PHASE}: progress"
    assert events[3] == f"{PHASE}: sync"
    assert events[4] == f"{PHASE}: plan"
    assert events[5] == f"{PHASE}: start phase"
    assert events[6] == f"{PHASE}: deliver"


def test_outline_file_overlap_waits_without_a_place_and_later_phase_starts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo, origin = world(tmp_path, second=True)
    set_shape(project, PHASE, ("module.py",))
    set_shape(project, SECOND, ("module.py",))
    add_phase(project, "third", 3, files=("third.py",))
    client = MilestonePulls(repo, origin)
    install_evidence(monkeypatch, client)
    plan_slugs: list[str] = []
    plan_commits: dict[str, int] = {}
    lock = Lock()

    def on_plan(call: Call) -> None:
        slug = plan_slug(call)
        with lock:
            plan_slugs.append(slug)
            plan_commits[slug] = len(client.commits)

    adapter = parallel_runner(on_plan=on_plan)
    result = drive(repo, client, adapter)
    assert result.result == "ready", result
    assert result.peak_active == 2
    assert set(plan_slugs[:2]) == {PHASE, "third"}
    assert plan_slugs[2] == SECOND
    assert plan_commits[SECOND] >= 1
    from orchestra.stage.deliver.milestone_schedule import read_log

    log = read_log(milestone.directory(repo, SLUG) / "schedule.jsonl")
    active = [entry for entry in log if entry["event"] == "active"]
    assert [entry["phase"] for entry in active[:2]] == [PHASE, "third"]
    for entry in log:
        count = entry["active"]
        assert isinstance(count, int) and count <= 2
    second_active = next(entry for entry in active if entry["phase"] == SECOND)
    first_end = next(entry for entry in log if entry["event"] == "end" and entry["phase"] == PHASE)
    first_time, second_time = first_end["time"], second_active["time"]
    assert isinstance(first_time, (int, float)) and isinstance(second_time, (int, float))
    assert first_time <= second_time


def test_plan_file_overlap_takes_claims_in_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, repo, origin = world(tmp_path, second=True)
    client = MilestonePulls(repo, origin)
    install_evidence(monkeypatch, client)
    planning = Barrier(2)
    builds = Lock()
    active_builds = 0
    maximum_builds = 0

    def on_plan(call: Call) -> None:
        planning.wait(10)

    def on_build(call: Call) -> None:
        nonlocal active_builds, maximum_builds
        with builds:
            active_builds += 1
            maximum_builds = max(maximum_builds, active_builds)
        time.sleep(0.01)
        with builds:
            active_builds -= 1

    adapter = parallel_runner(on_plan=on_plan, on_build=on_build)
    result = drive(repo, client, adapter)
    assert result.result == "ready", result
    assert result.peak_active == 2
    assert maximum_builds == 1
    entries = (milestone.directory(repo, SLUG) / "run.log").read_text().splitlines()
    assert any("held by overlapping phase" in entry for entry in entries)
    assert result.file_waits[SECOND] >= 0.0


def test_sync_runs_once_when_no_phase_is_active(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, repo, origin = world(tmp_path, second=True)
    client = MilestonePulls(repo, origin)
    install_evidence(monkeypatch, client)
    adapter = parallel_runner()
    synced: list[str] = []
    planned: list[str] = []

    def fake_sync(*args: object, **kwargs: object) -> SyncResult:
        schedule = milestone.directory(repo, SLUG) / "schedule.jsonl"
        entries = schedule.read_text().splitlines() if schedule.is_file() else []
        synced.append(str(len(entries)))
        return SyncResult("current")

    original_behave = adapter.behave

    def answer(call: Call) -> str | AgentResult | None:
        if call.role == "plan":
            planned.append(plan_slug(call))
        return original_behave(call)

    adapter.behave = answer
    monkeypatch.setattr(milestone, "sync_main", fake_sync)
    result = drive(repo, client, adapter)
    assert result.result == "ready", result
    assert synced == ["0"]
    assert len(planned) == 2


def test_four_phases_run_under_limit_three(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project, repo, origin = world(tmp_path, second=True)
    add_phase(project, "third", 3)
    add_phase(project, "fourth", 4)
    client = MilestonePulls(repo, origin)
    install_evidence(monkeypatch, client)
    adapter = parallel_runner()
    result = drive(repo, client, adapter, parallel=3)
    assert result.result == "ready", result
    assert result.parallel == 3
    assert result.peak_active == 3
    assert len(result.longest_chain) == 1
    from orchestra.stage.deliver.milestone_schedule import read_log

    log = read_log(milestone.directory(repo, SLUG) / "schedule.jsonl")
    for entry in log:
        count = entry["active"]
        assert isinstance(count, int) and count <= 3
    assert len(client.pulls) == 5


def test_a_phase_with_progress_starts_before_an_earlier_phase(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo, origin = world(tmp_path, second=True)
    second = project.resolve("score:phase", SECOND)
    project.supersede(
        second["id"],
        body=(second.get("body") or "").replace("base: main", "base: milestone/launch"),
    )
    git(repo, "branch", "phase/second", "main")
    git(repo, "push", "-q", "origin", "main:refs/heads/milestone/launch")
    git(repo, "branch", "milestone/launch", "main")
    client = MilestonePulls(repo, origin)
    install_evidence(monkeypatch, client)
    adapter = parallel_runner()
    result = drive(repo, client, adapter)
    assert result.result == "ready", result
    from orchestra.stage.deliver.milestone_schedule import read_log

    log = read_log(milestone.directory(repo, SLUG) / "schedule.jsonl")
    active = [entry for entry in log if entry["event"] == "active"]
    assert active[0]["phase"] == SECOND
    _ = PHASE


def test_stop_time_holds_a_phase_without_progress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, repo, origin = world(tmp_path)
    client = MilestonePulls(repo, origin)
    install_evidence(monkeypatch, client)
    adapter = parallel_runner()
    result = drive(repo, client, adapter, parallel=2, may_start_phase=lambda: False)
    assert (result.result, result.reason) == ("stopped", "stop-time")
    assert len(client.pulls) == 0
