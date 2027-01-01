from __future__ import annotations

import io
from collections.abc import Callable
from pathlib import Path
from threading import Barrier

import pytest
from deliver_run_support import Call, FakeClock, FakeRunner
from deliver_support import EFFORT, LANDING, PHASE, PHASE_BODY, git, make_world

from orchestra.canon.project import Project
from orchestra.canon.workspace import Workspace
from orchestra.conductor.landing.merge_evidence import POST_MERGE_BASIS
from orchestra.score.planning.blueprint import current_blueprint_record
from orchestra.stage.deliver import job, milestone, milestone_job, queue_run, queue_store
from orchestra.stage.deliver.routing import NoRunner
from orchestra.views.cli import architecture_context, render_brief
from tests.deliver.test_merge_loop_ci import MILESTONE_CONFIG
from tests.deliver.test_milestone_loop import (
    SECOND,
    SLUG,
    Cut,
    MilestonePulls,
    install_evidence,
    runner,
    world,
)


def standalone(project: Project, slug: str) -> None:
    project.create(
        record_type="score:phase",
        subject=slug,
        payload={"title": slug, "ordinal": 3, "effort": EFFORT},
        body=f"{PHASE_BODY}\n\n## Requires\n\nnone\n\n## Provides\n\nnone\n\n"
        + LANDING.replace("phase/ph", f"phase/{slug}"),
    )


def driver(
    repo: Path, adapter: FakeRunner, client: MilestonePulls, clock: FakeClock
) -> queue_run.Runner:
    return queue_run.Runner(
        Workspace(repo),
        repo,
        repo,
        io.StringIO(),
        render_brief,
        architecture_context,
        adapter_for=lambda spec: adapter,
        client_for=lambda path: client,
        clock=clock.time,
        sleep=clock.sleep,
    )


def run_directory(root: Path) -> Path:
    run_dir = job.runs_dir(root) / "test"
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def test_invalid_check_routing_stops_a_queued_phase_as_phase_failed(tmp_path: Path) -> None:
    _, repo = make_world(tmp_path)
    (repo / "orchestra.local.toml").write_text(
        '[verification.routing]\npolicy = "random"\n', encoding="utf-8"
    )
    clock = FakeClock()
    queue = driver(repo, runner(), MilestonePulls(repo, tmp_path), clock)
    with pytest.raises(milestone.Stopped) as stopped:
        queue.deliver_phase(PHASE)
    assert stopped.value.result.reason == "phase-failed"
    assert "verification.routing.policy" in str(stopped.value)


def test_parallel_crash_recovery_runs_serially_until_charged_items_finish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo, origin = world(tmp_path)
    workspace = Workspace(repo)
    for slug in ("first", "second", "third", "fourth"):
        standalone(project, slug)
        queue_store.add(workspace, repo, slug, phase=True)
    root = queue_store.directory(repo)
    run_dir = run_directory(root)
    with queue_store.edit(root) as entries:
        for entry in entries[:2]:
            entry["status"] = "running"
            entry["result"] = {"run_id": run_dir.name, "started_at": 500}
    parallel = Barrier(2)
    recovered: list[str] = []

    def item(
        self: queue_run.Runner,
        directory: Path,
        kind: str,
        slug: str,
        may_start: Callable[[], bool],
        gate: milestone.PhaseGate,
        cancelled: Callable[[], bool],
    ) -> milestone.MilestoneResult:
        if slug in ("first", "second"):
            assert [
                entry["slug"] for entry in queue_store.items(root) if entry["status"] == "running"
            ] == [slug]
            recovered.append(slug)
            if slug == "first":
                raise Cut
        else:
            parallel.wait(5)
        return milestone.MilestoneResult("ready", phase=slug)

    monkeypatch.setattr(queue_run.Runner, "item", item)
    clock = FakeClock()
    queue = driver(repo, runner(), MilestonePulls(repo, origin), clock)
    with pytest.raises(Cut):
        queue_run.run(root, run_dir, 2000, queue, parallel=2)
    assert [entry["crashes"] for entry in queue_store.items(root)] == [1, 1, 0, 0]
    clock.sleep(1)
    assert queue_run.run(root, run_dir, 2000, queue, parallel=2)["reason"] == "complete"
    entries = queue_store.items(root)
    assert [entry["crashes"] for entry in entries] == [2, 1, 0, 0]
    assert [entry["status"] for entry in entries] == ["stopped", "done", "done", "done"]
    assert recovered == ["first", "second"]
    report = job.read_json_object(run_dir / "report.json")
    assert report is not None and report["peak_overlap"] == 2


def test_twice_killed_item_stops_and_next_item_runs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project, repo, origin = world(tmp_path)
    standalone(project, "next")
    queue_store.add(Workspace(repo), repo, SLUG)
    queue_store.add(Workspace(repo), repo, "next", phase=True)
    root = queue_store.directory(repo)
    run_dir = run_directory(root)
    client = MilestonePulls(repo, origin)
    adapter = runner()
    clock = FakeClock()
    queue = driver(repo, adapter, client, clock)

    def die(call: Call) -> str:
        raise Cut

    with monkeypatch.context() as patch:
        patch.setattr(adapter, "behave", die)
        for _ in range(2):
            with pytest.raises(Cut):
                queue_run.run(root, run_dir, clock.time() + 1000, queue)
    assert queue_run.run(root, run_dir, clock.time() + 1000, queue)["reason"] == "complete"
    first, second = queue_store.items(root)
    assert first["status"] == "stopped" and first["crashes"] == 2
    assert second["status"] == "done"


@pytest.mark.parametrize("role", ["build", "review", "repair"])
def test_delivery_no_runner_leaves_item_pending(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    role: str,
) -> None:
    config = MILESTONE_CONFIG
    if role == "repair":
        config = config.replace("test ! -e BROKEN", "grep -qx pass module.py")
    _, repo, origin = world(tmp_path, land=config)
    queue_store.add(Workspace(repo), repo, SLUG)
    root = queue_store.directory(repo)
    adapter = runner()
    original = adapter.behave

    def no_runner(call: Call) -> str | None:
        if call.role == role and not (role == "review" and call.cwd.name == "tree"):
            raise NoRunner(f"no runner can take the {role} job")
        if role == "repair" and call.role == "build":
            for tree in call.tasks.values():
                (tree / "module.py").write_text("blocked = True\n")
            return None
        result = original(call)
        assert result is None or isinstance(result, str)
        return result

    monkeypatch.setattr(adapter, "behave", no_runner)
    clock = FakeClock()
    queue = driver(repo, adapter, MilestonePulls(repo, origin), clock)
    result = queue_run.run(root, run_directory(root), clock.time() + 1000, queue)
    assert result["reason"] == "no-quota"
    assert queue_store.items(root)[0]["status"] == "pending"


def test_deadline_holds_next_phase_even_with_plan(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project, repo, origin = world(tmp_path, second=True)
    queue_store.add(Workspace(repo), repo, SLUG)
    root = queue_store.directory(repo)
    client = MilestonePulls(repo, origin)
    install_evidence(monkeypatch, client)
    clock = FakeClock()
    adapter = runner()
    queue = driver(repo, adapter, client, clock)
    assert queue_run.run(root, run_directory(root), clock.time(), queue)["reason"] == "stop-time"

    original = client.squash_merge

    def merge(number: int, head_sha: str) -> None:
        original(number, head_sha)
        clock.sleep(1000)

    monkeypatch.setattr(client, "squash_merge", merge)
    result = queue_run.run(root, run_directory(root), clock.time() + 500, queue)
    assert result["reason"] == "stop-time"
    assert current_blueprint_record(project.records(), SECOND) is None
    assert queue_store.items(root)[0]["status"] == "pending"
    monkeypatch.setattr(client, "squash_merge", original)
    assert (
        queue_run.run(root, run_directory(root), clock.time() + 500, queue)["reason"] == "complete"
    )
    assert client.merge_bases == ["milestone/launch", "milestone/launch"]


def test_restart_mid_milestone_does_not_repeat_a_merge(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, repo, origin = world(tmp_path, second=True)
    root = queue_store.directory(repo)
    queue_store.add(Workspace(repo), repo, SLUG)
    clock = FakeClock()
    client = MilestonePulls(repo, origin)
    install_evidence(monkeypatch, client)
    adapter = runner()
    queue = driver(repo, adapter, client, clock)
    original = client.squash_merge

    def die_after_merge(number: int, expected_head: str) -> None:
        original(number, expected_head)
        raise Cut

    run_dir = run_directory(root)
    until = clock.time() + 1000
    with monkeypatch.context() as patch:
        patch.setattr(client, "squash_merge", die_after_merge)
        with pytest.raises(Cut):
            queue_run.run(root, run_dir, until, queue)
    assert queue_run.run(root, run_dir, until, queue)["reason"] == "complete"
    assert adapter.roles().count("plan") == 2
    assert client.merge_bases == ["milestone/launch", "milestone/launch"]
    assert queue_store.items(root)[0]["crashes"] == 1


def test_repeated_environment_failure_stops_the_queue(tmp_path: Path) -> None:
    config = MILESTONE_CONFIG.replace("test ! -e BROKEN", "grep -qx pass module.py")
    project, repo, origin = world(tmp_path, land=config)
    root = queue_store.directory(repo)
    for slug in ("first", "second", "third"):
        standalone(project, slug)
        queue_store.add(Workspace(repo), repo, slug, phase=True)
    adapter = runner()
    original = adapter.behave

    def answer(call: Call) -> str | None:
        if call.role == "build":
            for tree in call.tasks.values():
                (tree / "module.py").write_text("blocked = True\n")
            return None
        if call.role == "repair":
            return "BLOCKED lane-1: environment: tool unavailable"
        value = original(call)
        assert value is None or isinstance(value, str)
        return value

    adapter.behave = answer
    clock = FakeClock()
    client = MilestonePulls(repo, origin)
    queue = driver(repo, adapter, client, clock)
    result = queue_run.run(root, run_directory(root), clock.time() + 1000, queue)
    assert (result["reason"], result["exit_code"]) == ("environment-failure", 1)
    first, second, third = queue_store.items(root)
    assert [item["status"] for item in (first, second, third)] == ["stopped", "pending", "pending"]
    prior, repeated = first["result"], second["result"]
    assert isinstance(prior, dict) and isinstance(repeated, dict)
    assert prior["failure_signature"] == repeated["failure_signature"]
    assert prior["url"] and repeated["url"]
    assert "environment-failure" in str(second["note"])


def test_active_milestone_stops_only_its_item(tmp_path: Path) -> None:
    project, repo, origin = world(tmp_path)
    standalone(project, "next")
    root = queue_store.directory(repo)
    queue_store.add(Workspace(repo), repo, SLUG)
    queue_store.add(Workspace(repo), repo, "next", phase=True)
    clock = FakeClock()
    queue = driver(repo, runner(), MilestonePulls(repo, origin), clock)
    with milestone_job.foreground_run(repo, SLUG):
        result = queue_run.run(root, run_directory(root), clock.time() + 1000, queue)
    assert result["reason"] == "complete"
    first, second = queue_store.items(root)
    stopped = first["result"]
    assert isinstance(stopped, dict) and stopped["reason"] == "milestone-active"
    assert second["status"] == "done"


def test_open_post_merge_finding_holds_pending_queue(tmp_path: Path) -> None:
    project, repo, origin = world(tmp_path)
    queue_store.add(Workspace(repo), repo, SLUG)
    project.create(
        record_type="tuner:finding",
        subject=PHASE,
        payload={
            "phase": PHASE,
            "effort": EFFORT,
            "needs": "human",
            "basis": POST_MERGE_BASIS + "1",
            "claim": "Failed",
            "invalidated_when": "The rerun passes",
        },
        body="## Evidence\n\nFailed.\n\n## Consequence\n\nStops.\n\n## Follow-up\n\nFix it.",
    )
    root = queue_store.directory(repo)
    adapter = runner()
    clock = FakeClock()
    queue = driver(repo, adapter, MilestonePulls(repo, origin), clock)
    result = queue_run.run(root, run_directory(root), clock.time() + 1000, queue)
    assert (result["reason"], result["exit_code"]) == ("post-merge-failed", 1)
    assert queue_store.items(root)[0]["status"] == "pending"
    assert not adapter.calls


def test_deadline_after_standalone_plan_holds_the_branch(tmp_path: Path) -> None:
    project, repo, origin = world(tmp_path)
    standalone(project, "next")
    queue_store.add(Workspace(repo), repo, "next", phase=True)
    root = queue_store.directory(repo)
    clock = FakeClock()
    adapter = runner()
    original = adapter.behave

    def plan_across_deadline(call: Call) -> str | None:
        result = original(call)
        if call.role == "plan":
            clock.sleep(500)
        assert result is None or isinstance(result, str)
        return result

    adapter.behave = plan_across_deadline
    client = MilestonePulls(repo, origin)
    queue = driver(repo, adapter, client, clock)
    assert (
        queue_run.run(root, run_directory(root), clock.time() + 100, queue)["reason"] == "stop-time"
    )
    assert queue_store.items(root)[0]["status"] == "pending"
    assert current_blueprint_record(project.records(), "next") is not None
    assert not client.pulls
    assert git(repo, "branch", "--list", "phase/next") == ""
    assert (
        queue_run.run(root, run_directory(root), clock.time() + 100, queue)["reason"] == "complete"
    )
    assert adapter.roles().count("plan") == 1
