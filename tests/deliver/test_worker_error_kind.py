from __future__ import annotations

import os
import signal
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from canon_support import create, make_project

from orchestra.canon.errors import StoreError, StoreLockError
from orchestra.canon.replica_lock import replica_lock
from orchestra.canon.types import Record
from orchestra.conductor.agents.runs import phase_runs
from orchestra.conductor.tasks.wave import WaveError
from orchestra.score.workflow.workflow_blockers import PhaseDependencyError, phase_blockers
from orchestra.stage import deliver
from orchestra.stage.deliver import job, worker
from orchestra.stage.deliver.progress import log_directory

PHASE = "build"
RUN_ID = "run-1"


def _wait_for_lock(directory: Path) -> None:
    with replica_lock(directory, exclusive=True, deadline=time.monotonic() + 0.05):
        pytest.fail("acquired the held replica lock")


@pytest.mark.parametrize(
    ("scenario", "kind", "cause"),
    [
        ("direct-lock", "store-locked", "store-locked"),
        ("wrapped-lock", "store-locked", "store-locked"),
        ("dependency", "dependency", "dependency"),
        ("mixed-chain", "dependency", "dependency"),
        ("plain-store-error", None, "store-locked"),
        ("implicit-context", None, "crashed"),
        ("unknown", None, "crashed"),
    ],
)
def test_worker_records_crash_kind_for_the_run_reader(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
    kind: str | None,
    cause: str,
) -> None:
    repo = tmp_path / "repo"
    project = make_project(repo)
    create(project, "score:effort", "effort", {"goal": "Goal", "kind": "deliver"})
    create(
        project,
        "score:phase",
        PHASE,
        {"title": PHASE, "ordinal": 1, "effort": "effort"},
        "## Problem\n\nText.\n\n## Approach\n\nText.\n\n## Exit criteria\n\nText.\n\n## Landing\n",
    )
    phase: Record = project.resolve("score:phase", PHASE)
    phase["payload"]["depends_on"] = ["missing"]
    replica = tmp_path / "replica"
    replica.mkdir()

    def fail(*args: object, **kwargs: object) -> None:
        if scenario in {"direct-lock", "wrapped-lock", "mixed-chain", "implicit-context"}:
            try:
                with replica_lock(replica, exclusive=True), ThreadPoolExecutor() as threads:
                    threads.submit(_wait_for_lock, replica).result(timeout=2)
            except StoreLockError as error:
                if scenario == "direct-lock":
                    raise
                if scenario == "wrapped-lock":
                    raise WaveError("wave failed") from error
                if scenario == "implicit-context":
                    raise WaveError("wave failed") from None
                try:
                    phase_blockers([phase], PHASE)
                except PhaseDependencyError as dependency:
                    raise dependency from error
        if scenario == "dependency":
            try:
                phase_blockers([phase], PHASE)
            except PhaseDependencyError as error:
                raise WaveError("wave failed") from error
        if scenario == "plain-store-error":
            raise StoreError("database is locked")
        if scenario == "unknown":
            raise RuntimeError("unexpected failure")
        pytest.fail(f"{scenario} did not raise")

    monkeypatch.setattr(deliver, "deliver", fail)
    run_dir = log_directory(repo, PHASE) / "runs" / RUN_ID
    run_dir.mkdir(parents=True)
    job.write_json(
        run_dir / "request.json",
        {"run_id": RUN_ID, "phase": PHASE, "start": str(repo), "repo": str(repo)},
    )
    driver_fd, worker_fd = os.pipe()
    previous = signal.getsignal(signal.SIGTERM)
    try:
        assert worker.run(run_dir, driver_fd, worker_fd) == 0
    finally:
        signal.signal(signal.SIGTERM, previous)

    result = job.poll(repo, PHASE, run_id=RUN_ID)
    assert (result["reason"], result["exit_code"]) == ("crashed", 2)
    assert ("error_kind" in result) == (kind is not None)
    assert result.get("error_kind") == kind
    (run,) = phase_runs(repo, PHASE)
    assert run.cause == cause
    assert result["error"] == f"{PHASE}: {run.detail}"
