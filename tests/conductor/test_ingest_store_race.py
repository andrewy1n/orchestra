"""The post-merge evidence write tolerates another process that writes to the store."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from pathlib import Path

import pytest

from orchestra.canon.errors import StaleWriteError
from orchestra.canon.project import Project, open_store
from orchestra.canon.types import JsonObject, Record
from orchestra.score.planning.repair import REPAIR_TYPE
from orchestra.stage.after_merge import AfterMergeError
from orchestra.stage.ingest import ingest_results
from orchestra.stage.repair_sources import RepairSourceError
from orchestra.tuner.evidence import ingest
from orchestra.tuner.evidence.evidence_facts import CHECK_RUN_TYPE, FINDING_TYPE
from orchestra.tuner.evidence.ingest import STORE_ATTEMPTS, ingest_bundles
from tests.conductor.test_after_merge_findings import (
    PHASE_AREA_LEVEL,
    World,
    areas,
    world,
)

__all__ = ["areas", "world"]

ApplyAtSnapshot = Callable[..., tuple[Record, ...]]


@pytest.fixture(autouse=True)
def _unpinned_store(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("CANON_STORE", "ORCHESTRA_STORE"):
        monkeypatch.delenv(name, raising=False)


class Rival:
    """Another process that writes to the store just before the nth apply of this one."""

    def __init__(
        self,
        world: World,
        monkeypatch: pytest.MonkeyPatch,
        *,
        before_apply: int,
        copies_operations: bool = False,
        always: bool = False,
    ) -> None:
        self.world = world
        self.applies = 0
        self.writes = 0
        self._target = before_apply
        self._copies = copies_operations
        self._always = always
        self._real: ApplyAtSnapshot = Project.apply_at_snapshot
        monkeypatch.setattr(Project, "apply_at_snapshot", self._patched())

    def _patched(self) -> ApplyAtSnapshot:
        def apply(
            project: Project, operations: Iterable[JsonObject], token: str, **options: object
        ) -> tuple[Record, ...]:
            self.applies += 1
            planned = list(operations)
            if self.applies == self._target or (self._always and self.applies >= self._target):
                self._write(planned)
            return self._real(project, planned, token, **options)

        return apply

    def _write(self, planned: list[JsonObject]) -> None:
        self.writes += 1
        other = open_store(self.world.store)
        if self._copies:
            self._real(other, planned, other.change_token())
        else:
            self.world.area(f"rival-area-{self.writes}")


def _stored_runs(world: World) -> list[str]:
    return [run["id"] for run in world.records(CHECK_RUN_TYPE)]


@pytest.mark.usefixtures("areas")
def test_evidence_that_another_process_stored_first_is_stored_once(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.landed_head()
    world.produce(PHASE_AREA_LEVEL)
    rival = Rival(world, monkeypatch, before_apply=1, copies_operations=True)

    written = ingest_bundles(open_store(world.store), world.repo, [world.bundle])

    assert rival.writes == 1
    assert len(_stored_runs(world)) == len(set(_stored_runs(world))) > 0
    assert written == []
    assert open_store(world.store).validate() == []


@pytest.mark.usefixtures("areas")
def test_evidence_is_stored_after_an_unrelated_write_between_read_and_apply(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.landed_head()
    world.produce(PHASE_AREA_LEVEL)
    rival = Rival(world, monkeypatch, before_apply=1)

    written = ingest_bundles(open_store(world.store), world.repo, [world.bundle])

    assert rival.writes == 1
    assert sorted(run["id"] for run in written) == sorted(_stored_runs(world))
    assert len(written) > 0


@pytest.mark.usefixtures("areas")
def test_findings_are_written_once_after_a_write_between_read_and_apply(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.landed_head()
    world.produce(PHASE_AREA_LEVEL)
    rival = Rival(world, monkeypatch, before_apply=2)

    ingested = ingest_results(open_store(world.store), world.repo, Path(world.bundle))

    assert rival.writes == 1
    assert len(ingested.findings) == 1
    assert [finding["id"] for finding in world.records(FINDING_TYPE)] == [
        finding["id"] for finding in ingested.findings
    ]
    assert open_store(world.store).validate() == []


@pytest.mark.usefixtures("areas")
def test_a_store_that_keeps_changing_raises_the_stale_write_after_a_fixed_number_of_attempts(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.landed_head()
    world.produce(PHASE_AREA_LEVEL)
    rival = Rival(world, monkeypatch, before_apply=1, always=True)

    with pytest.raises(StaleWriteError):
        ingest_bundles(open_store(world.store), world.repo, [world.bundle])

    assert 1 < rival.applies < 20
    assert _stored_runs(world) == []


@pytest.mark.usefixtures("areas")
@pytest.mark.parametrize("always", [False, True], ids=["rival-writes-once", "rival-keeps-writing"])
def test_repairs_restart_from_a_fresh_snapshot(
    world: World, monkeypatch: pytest.MonkeyPatch, always: bool
) -> None:
    world.landed_head()
    world.produce(PHASE_AREA_LEVEL)
    target = open_store(world.store)
    rival = Rival(world, monkeypatch, before_apply=3, always=always)
    pauses: list[float] = []
    monkeypatch.setattr(ingest, "sleep", pauses.append)
    if always:
        with pytest.raises(AfterMergeError) as caught:
            ingest_results(target, world.repo, world.bundle)
        repair_error = caught.value.__cause__
        assert isinstance(repair_error, RepairSourceError)
        assert isinstance(repair_error.__cause__, StaleWriteError)
        assert rival.writes == STORE_ATTEMPTS
        assert len(pauses) == STORE_ATTEMPTS - 1
        assert world.records(REPAIR_TYPE) == []
    else:
        result = ingest_results(target, world.repo, world.bundle)
        assert len(result.findings) == 1
        assert rival.applies == 4
        assert rival.writes == 1
        assert len(pauses) == 1
        assert len(world.records(REPAIR_TYPE)) == 1
    assert all(0 <= pause <= 0.5 for pause in pauses)
