from __future__ import annotations

import io
import itertools
from pathlib import Path
from threading import Barrier, Event, Lock, current_thread

import pytest
from deliver_run_support import Call, FakeClock, FakeRunner
from deliver_support import EFFORT, LANDING, PHASE, PHASE_BODY, git

from orchestra.canon.types import JsonObject
from orchestra.canon.workspace import Workspace
from orchestra.conductor.agents import AgentResult
from orchestra.stage.deliver import milestone, queue_run, queue_store
from orchestra.views.cli import architecture_context, render_brief
from tests.deliver.test_milestone_loop import (
    SECOND,
    SLUG,
    MilestonePulls,
    install_evidence,
    runner,
    world,
)
from tests.deliver.test_queue_run import run_directory, standalone
from tests.stage.test_plan_write import reply

TARGETS = {PHASE: "base.txt", "p2": "module.py", "single": "third.txt"}


class QueuePulls(MilestonePulls):
    def squash_merge(self, number: int, expected_head: str) -> None:
        pull = self._pull(number)
        assert not pull.merged
        self.merge_bases.append(pull.base_branch)
        pull.squash_merge(number, expected_head)
        self.commits[number] = pull.base_tip()


def queue_world(tmp_path: Path):
    project, repo, origin = world(tmp_path)
    (repo / "third.txt").write_text("third\n")
    git(repo, "add", "third.txt")
    git(repo, "commit", "-qm", "Add third file")
    git(repo, "push", "-q", "origin", "main")
    project.create(
        record_type="score:milestone",
        subject="other",
        payload={"title": "Other", "ordinal": 2, "effort": EFFORT},
        body="## Goal\n\nShip another.\n\n## Exit criteria\n\n- It ships.\n",
    )
    project.create(
        record_type="score:phase",
        subject="p2",
        payload={"title": "P2", "ordinal": 2, "effort": EFFORT, "milestone": "other"},
        body=f"{PHASE_BODY}\n\n## Requires\n\nnone\n\n## Provides\n\nnone\n\n"
        + LANDING.replace("phase/ph", "phase/p2"),
    )
    project.create(
        record_type="score:phase",
        subject="single",
        payload={"title": "Single", "ordinal": 3, "effort": EFFORT},
        body=f"{PHASE_BODY}\n\n## Requires\n\nnone\n\n## Provides\n\nnone\n\n"
        + LANDING.replace("phase/ph", "phase/single"),
    )
    return project, repo, origin


def unique_reply(call: Call) -> str:
    first = call.prompt.splitlines()[0]
    slug = first.split()[3] if first.startswith("# Plan phase ") else "ph"
    if call.tasks:
        slug = next(iter(call.tasks)).removesuffix("-task")
    target = TARGETS.get(slug, "module.py")
    new_test = f"tests/old/test_{slug}.py"
    return (
        reply()
        .replace('"slug": "task"', f'"slug": "{slug}-task"')
        .replace("`module.py`", f"`{target}`")
        .replace('"module.py"', f'"{target}"')
        .replace("`tests/old/test_new.py`", f"`{new_test}`")
        .replace('"tests/old/test_new.py"', f'"{new_test}"')
    )


def custom_runner(
    *,
    barrier: Barrier | None = None,
    same_target: str | None = None,
) -> FakeRunner:
    base = runner()
    normal = base.behave
    counter = itertools.count(1)
    lock = Lock()

    def answer(call: Call) -> str | AgentResult | None:
        if call.role == "plan":
            first = call.prompt.splitlines()[0]
            slug = first.split()[3]
            with lock:
                number = next(counter)
            text = unique_reply(call)
            if same_target is not None:
                text = text.replace(f"`{TARGETS.get(slug, 'module.py')}`", f"`{same_target}`")
                text = text.replace(f'"{TARGETS.get(slug, "module.py")}"', f'"{same_target}"')
            return text.replace('"slug": "task"', f'"slug": "task-{number}"')
        if call.role == "build":
            if barrier is not None:
                barrier.wait(10)
            for task, root in call.tasks.items():
                slug = task.removesuffix("-task")
                target = TARGETS.get(slug, "module.py")
                if same_target is not None and slug in {PHASE, "single"}:
                    target = same_target
                (root / target).write_text(f"{slug}\n")
            return None
        result = normal(call)
        assert result is None or isinstance(result, (str, AgentResult))
        return result

    base.behave = answer
    return base


def queue_driver(repo: Path, adapter: FakeRunner, client: MilestonePulls) -> queue_run.Runner:
    clock = FakeClock()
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


def test_queue_runs_two_milestones_and_a_standalone_phase_under_one_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo, origin = queue_world(tmp_path)
    workspace = Workspace(repo)
    queue_store.add(workspace, repo, SLUG)
    queue_store.add(workspace, repo, "other")
    queue_store.add(workspace, repo, "single", phase=True)
    root = queue_store.directory(repo)
    client = QueuePulls(repo, origin)
    install_evidence(monkeypatch, client)
    barrier = Barrier(3)
    adapter = custom_runner(barrier=barrier)
    result = queue_run.run(
        root,
        run_directory(root),
        2000,
        queue_driver(repo, adapter, client),
        parallel=3,
    )
    assert result["reason"] == "complete", result
    assert [item["status"] for item in queue_store.items(root)] == ["done", "done", "done"]
    assert len(client.pulls) == 5
    for slug in (PHASE, "p2"):
        assert project.resolve("score:phase", slug)["lifecycle_state"] == "done"
    assert project.resolve("score:phase", "single")["lifecycle_state"] == "in_progress"


def test_queue_wakes_a_place_waiter_when_a_milestone_phase_frees_a_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo, origin = world(tmp_path, second=True)
    (repo / "third.txt").write_text("third\n")
    git(repo, "add", "third.txt")
    git(repo, "commit", "-qm", "Add third file")
    git(repo, "push", "-q", "origin", "main")
    standalone(project, "single")
    workspace = Workspace(repo)
    queue_store.add(workspace, repo, SLUG)
    queue_store.add(workspace, repo, "single", phase=True)
    root = queue_store.directory(repo)
    client = QueuePulls(repo, origin)
    install_evidence(monkeypatch, client)
    both_active = Event()
    second_go = Event()
    started = 0
    started_lock = Lock()
    base = custom_runner()
    normal = base.behave

    def answer(call: Call) -> str | AgentResult | None:
        nonlocal started
        if call.role == "plan":
            slug = call.prompt.splitlines()[0].split()[3]
            if slug in {PHASE, SECOND}:
                with started_lock:
                    started += 1
                    if started == 2:
                        both_active.set()
            if slug == SECOND:
                assert second_go.wait(10)
            if slug == "single":
                second_go.set()
        return normal(call)

    base.behave = answer
    original_items = queue_store.items
    main_thread = current_thread()
    calls = 0

    def gated_items(directory: Path) -> list[JsonObject]:
        nonlocal calls
        rows = original_items(directory)
        if current_thread() is main_thread:
            calls += 1
            if calls == 2:
                assert both_active.wait(10)
        return rows

    monkeypatch.setattr(queue_store, "items", gated_items)
    try:
        result = queue_run.run(
            root,
            run_directory(root),
            2000,
            queue_driver(repo, base, client),
            parallel=2,
        )
    finally:
        second_go.set()
    assert result["reason"] == "complete", result
    assert [item["status"] for item in queue_store.items(root)] == ["done", "done"]
    for slug in (PHASE, SECOND):
        assert project.resolve("score:phase", slug)["lifecycle_state"] == "done"


def test_claims_cover_a_milestone_phase_and_a_standalone_item(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, repo, origin = queue_world(tmp_path)
    workspace = Workspace(repo)
    queue_store.add(workspace, repo, SLUG)
    queue_store.add(workspace, repo, "single", phase=True)
    root = queue_store.directory(repo)
    client = QueuePulls(repo, origin)
    install_evidence(monkeypatch, client)
    build_lock = Lock()
    builds = 0
    maximum = 0

    def on_build(call: Call) -> None:
        nonlocal builds, maximum
        with build_lock:
            builds += 1
            maximum = max(maximum, builds)
        import time

        time.sleep(0.02)
        with build_lock:
            builds -= 1

    base = custom_runner(same_target="module.py")
    normal = base.behave

    def answer(call: Call) -> str | AgentResult | None:
        if call.role == "build":
            on_build(call)
        return normal(call)

    base.behave = answer
    result = queue_run.run(
        root,
        run_directory(root),
        2000,
        queue_driver(repo, base, client),
        parallel=2,
    )
    assert result["reason"] == "complete", result
    assert maximum == 1
    logs = [
        (root / "phases" / "single" / "run.log").read_text(),
        (milestone.directory(repo, SLUG) / "run.log").read_text(),
    ]
    assert any("held by overlapping phase" in text for text in logs)
