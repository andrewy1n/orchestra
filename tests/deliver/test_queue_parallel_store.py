import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from threading import Barrier

import pytest
from deliver_run_support import FakeClock

from orchestra.canon.project import Project
from orchestra.canon.replica_lock import DEFAULT_WAIT
from orchestra.canon.turso_backend import TursoBackend
from orchestra.canon.workspace import Workspace
from orchestra.stage.deliver import milestone, queue_run, queue_store
from tests.canon.test_turso_backend import FakeReplica, FakeWorld
from tests.deliver.test_milestone_loop import MilestonePulls, runner, world
from tests.deliver.test_queue_parallel import queued
from tests.deliver.test_queue_run import driver, run_directory


@pytest.mark.parametrize("remote", [False, True], ids=["sqlite", "turso"])
def test_parallel_items_open_and_write_independent_projects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, remote: bool
) -> None:
    project, repo, origin = world(tmp_path)
    root = queued(repo, "first", "second")
    fake = FakeWorld()
    if remote:

        def connect(
            backend: TursoBackend, path: Path, sync_url: str, auth_token: str
        ) -> FakeReplica:
            return fake.connect(path, sync_url, auth_token)

        monkeypatch.setattr(TursoBackend, "_process_connect", connect)
        monkeypatch.setenv("CANON_TURSO_AUTH_TOKEN", "test-token")
        (project.store_path / "remote.json").write_text(
            '{"backend":"turso","sync_url":"libsql://example.turso.io"}'
        )
    opening = Barrier(2)
    writing = Barrier(2)
    projects: list[Project] = []

    def item(
        self: queue_run.Runner,
        directory: Path,
        kind: str,
        slug: str,
        may_start: Callable[[], bool],
        gate: milestone.PhaseGate,
        cancelled: Callable[[], bool],
    ) -> milestone.MilestoneResult:
        opening.wait(5)
        local = self.workspace.open()
        projects.append(local)
        phase = local.resolve("score:phase", slug)
        writing.wait(5)
        local.supersede(phase["id"], payload={**phase["payload"], "title": f"Written {slug}"})
        assert may_start(), f"{slug} did not finish writing before the queue deadline"
        return milestone.MilestoneResult("ready", phase=slug)

    monkeypatch.setattr(queue_run.Runner, "item", item)
    clock = FakeClock()
    run = replace(
        driver(repo, runner(), MilestonePulls(repo, origin), clock),
        workspace=Workspace(repo, opened=project),
        clock=time.monotonic,
    )
    deadline = time.monotonic() + DEFAULT_WAIT
    result = queue_run.run(root, run_directory(root), deadline, run, parallel=2)
    assert result["reason"] == "complete"
    assert [entry["status"] for entry in queue_store.items(root)] == ["done", "done"]
    assert len(projects) == 2 and projects[0] is not projects[1]
    assert all(local is not project for local in projects)
    assert bool(fake.connects) is remote
    for slug in ("first", "second"):
        assert (
            Workspace(repo).open().resolve("score:phase", slug)["payload"]["title"]
            == f"Written {slug}"
        )
