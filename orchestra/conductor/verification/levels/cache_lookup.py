from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from pathlib import Path

from orchestra.canon.check_run import CHECK_RUN_TYPE, read_check_runs
from orchestra.canon.types import Record
from orchestra.canon.workspace import Access, Workspace


def phase_cache_lookup(
    read: Callable[[], Iterable[Record]], phase: str, trigger: str
) -> Callable[[str], Sequence[Record]]:
    loaded: list[Record] | None = None

    def lookup(check_id: str) -> Sequence[Record]:
        nonlocal loaded
        if loaded is None:
            loaded = list(read())
        triggers = {trigger}
        if trigger == "phase-verify" and check_id == "test-impacted":
            triggers.add("task-close")
        return [
            run.record
            for run in read_check_runs(loaded, subject=phase)
            if run.phase == phase and run.trigger in triggers and run.check_name == check_id
        ]

    return lookup


def store_cache_lookup(
    root: Path, store: Path | None, phase: str, trigger: str
) -> Callable[[str], Sequence[Record]]:
    def read() -> list[Record]:
        workspace = Workspace.resolve(root, store, Access.READ)
        if workspace.pinned_without_records:
            return []
        return workspace.open().list(CHECK_RUN_TYPE)

    return phase_cache_lookup(read, phase, trigger)
