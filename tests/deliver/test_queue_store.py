from __future__ import annotations

from pathlib import Path

import pytest

from orchestra.canon.workspace import Workspace
from orchestra.stage.deliver import queue_store
from tests.deliver.test_milestone_loop import PHASE, PHASE_BODY, SLUG, world


def test_queue_edits_follow_align_and_preserve_order(tmp_path: Path) -> None:
    project, repo, _ = world(tmp_path)
    workspace = Workspace(repo)
    original = project.resolve("score:phase", PHASE)
    project.create(
        record_type="score:phase",
        subject="standalone",
        payload={key: value for key, value in original["payload"].items() if key != "milestone"},
        body=original.get("body", "").replace("phase/ph", "phase/standalone"),
    )
    records = project.records()
    root = queue_store.directory(repo)
    queue_store.add(workspace, repo, SLUG)
    queue_store.add(workspace, repo, "standalone", phase=True, position=1)
    assert [queue_store.key(item) for item in queue_store.items(root)] == [
        ("phase", "standalone"),
        ("milestone", SLUG),
    ]
    before = (root / "queue.json").read_bytes()
    with pytest.raises(ValueError, match="already queued"):
        queue_store.add(workspace, repo, SLUG)
    with pytest.raises(ValueError, match="standalone"):
        queue_store.add(workspace, repo, PHASE, phase=True)
    assert (root / "queue.json").read_bytes() == before
    with queue_store.edit(root) as items:
        items[0]["status"] = "running"
        items[1]["status"] = "done"
    with pytest.raises(ValueError, match="running"):
        queue_store.remove(repo, "standalone", phase=True)
    assert queue_store.remove(repo, finished=True) == 1
    assert queue_store.items(root)[0]["slug"] == "standalone"
    assert project.records() == records


def test_invalid_outline_leaves_queue_unchanged(tmp_path: Path) -> None:
    project, repo, _ = world(tmp_path)
    phase = project.resolve("score:phase", PHASE)
    project.supersede(phase["id"], body=PHASE_BODY)
    with pytest.raises(ValueError, match=PHASE):
        queue_store.add(Workspace(repo), repo, SLUG)
    assert not (queue_store.directory(repo) / "queue.json").exists()
