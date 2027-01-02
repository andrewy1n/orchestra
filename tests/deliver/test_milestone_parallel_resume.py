from __future__ import annotations

import io
import itertools
from pathlib import Path
from threading import Barrier, Lock, Thread

import pytest
from deliver_run_support import Call, FakeRunner
from deliver_support import PHASE, git

from orchestra.conductor.agents import AgentResult
from orchestra.stage.deliver import milestone
from tests.deliver.test_milestone_loop import (
    SECOND,
    MilestonePulls,
    install_evidence,
    runner,
    world,
)
from tests.deliver.test_milestone_parallel import add_phase, drive, plan_slug
from tests.stage.test_plan_write import reply


class Cut(BaseException):
    pass


TARGETS = {PHASE: "base.txt", SECOND: "module.py", "third": "third.txt"}


def three_phase_world(tmp_path: Path) -> tuple:
    project, repo, origin = world(
        tmp_path, second=True, config="\n[queue]\nshutdown_timeout_s = 60\n"
    )
    (repo / "third.txt").write_text("third\n")
    git(repo, "add", "third.txt")
    git(repo, "commit", "-qm", "Add third file")
    git(repo, "push", "-q", "origin", "main")
    add_phase(project, "third", 3)
    return project, repo, origin


def unique_reply(call: Call) -> str:
    slug = plan_slug(call)
    target = TARGETS[slug]
    new_test = f"tests/old/test_{slug}.py"
    return (
        reply()
        .replace('"slug": "task"', f'"slug": "{slug}-task"')
        .replace("`module.py`", f"`{target}`")
        .replace('"module.py"', f'"{target}"')
        .replace("`tests/old/test_new.py`", f"`{new_test}`")
        .replace('"tests/old/test_new.py"', f'"{new_test}"')
    )


def adapter_for(cut: str) -> FakeRunner:
    base = runner()
    normal = base.behave
    counter = itertools.count(1)
    lock = Lock()
    barrier = Barrier(3)
    planned: list[str] = []

    def answer(call: Call) -> str | AgentResult | None:
        if call.role == "plan":
            slug = plan_slug(call)
            with lock:
                planned.append(slug)
                number = next(counter)
            if cut == "plan":
                barrier.wait(10)
                if slug == PHASE:
                    raise Cut
            return unique_reply(call).replace('"slug": "task"', f'"slug": "task-{number}"')
        if call.role == "build":
            if cut == "build":
                barrier.wait(10)
                if any(task.startswith(f"{PHASE}-") for task in call.tasks):
                    raise Cut
            for task, root in call.tasks.items():
                slug = task.removesuffix("-task")
                target = TARGETS.get(slug, "module.py")
                (root / target).write_text(f"{slug}\n")
            return None
        result = normal(call)
        assert result is None or isinstance(result, (str, AgentResult))
        return result

    base.behave = answer
    return base


@pytest.mark.parametrize("cut", ["plan", "build", "merge"])
def test_three_active_phases_resume_after_a_cut(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cut: str
) -> None:
    project, repo, origin = three_phase_world(tmp_path)
    client = MilestonePulls(repo, origin)
    install_evidence(monkeypatch, client)
    original = client.squash_merge
    if cut == "merge":
        cut_once = [True]

        def cut_merge(number: int, expected_head: str) -> None:
            original(number, expected_head)
            if cut_once[0]:
                cut_once[0] = False
                raise Cut

        monkeypatch.setattr(client, "squash_merge", cut_merge)
    with pytest.raises(Cut):
        drive(repo, client, adapter_for(cut), parallel=3)
    if cut == "merge":
        monkeypatch.setattr(client, "squash_merge", original)
    result = drive(repo, client, adapter_for("none"), parallel=3)
    assert result.result == "ready", result
    assert len(client.pulls) == 4
    assert len(client.merge_bases) == 3
    for slug in TARGETS:
        record = project.resolve("score:phase", slug)
        assert record["lifecycle_state"] == "done"


def test_step_failure_counters_from_two_threads_do_not_overwrite(
    tmp_path: Path,
) -> None:
    directory = tmp_path / "run"
    directory.mkdir()
    lock = Lock()
    barrier = Barrier(2)
    stop = Barrier(2)

    def fail(*args: object) -> None:
        barrier.wait(10)
        raise RuntimeError("boom")

    def work(slug: str) -> None:
        steps = milestone.Steps(directory, io.StringIO(), state_lock=lock)
        with pytest.raises(milestone.Stopped):
            steps.call("deliver", slug, fail)
        stop.wait(10)

    threads = [Thread(target=work, args=(slug,)) for slug in ("a", "b")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
        assert not thread.is_alive()
    recorded = milestone.state(directory)
    assert recorded["deliver:a"] == 2
    assert recorded["deliver:b"] == 2
