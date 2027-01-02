from __future__ import annotations

import itertools
from pathlib import Path
from threading import Barrier, Lock

import pytest
from deliver_run_support import Call, FakeRunner
from deliver_support import PHASE, git

from orchestra.conductor.agents import AgentResult
from tests.deliver.test_milestone_loop import (
    MilestonePulls,
    install_evidence,
    runner,
    world,
)
from tests.deliver.test_milestone_parallel import drive
from tests.deliver.test_milestone_parallel_stops import unique_reply


def test_a_phase_updates_and_verifies_at_the_new_base_before_merge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, repo, origin = world(tmp_path, second=True)
    (repo / "shared.txt").write_text("one\ntwo\nthree\n")
    git(repo, "add", "shared.txt")
    git(repo, "commit", "-qm", "Add shared file")
    git(repo, "push", "-q", "origin", "main")
    client = MilestonePulls(repo, origin)
    install_evidence(monkeypatch, client)
    base = runner()
    normal = base.behave
    counter = itertools.count(1)
    lock = Lock()
    building = Barrier(2)
    reviews: list[str] = []

    def answer(call: Call) -> str | AgentResult | None:
        if call.role == "plan":
            assert not call.prompt.startswith("# Review")
            with lock:
                number = next(counter)
            return unique_reply(call).replace('"slug": "task"', f'"slug": "task-{number}"')
        if call.role == "build":
            building.wait(10)
            for task, root in call.tasks.items():
                if task.startswith(f"{PHASE}-"):
                    (root / "base.txt").write_text("ph\n")
                    (root / "shared.txt").write_text("one-ph\ntwo\nthree\n")
                else:
                    (root / "module.py").write_text("second\n")
                    (root / "shared.txt").write_text("one\ntwo\nthree-second\n")
            return None
        if call.role == "review" and call.cwd.name != "tree":
            with lock:
                reviews.append(str(call.cwd))
        result = normal(call)
        assert result is None or isinstance(result, (str, AgentResult))
        return result

    adapter = FakeRunner(answer)
    result = drive(repo, client, adapter)
    assert result.result == "ready", result
    assert len(client.commits) == 2
    assert len(client.merge_bases) == 2
    assert len(reviews) >= 3, reviews
    assert git(origin, "show", "milestone/launch:shared.txt") == "one-ph\ntwo\nthree-second"
