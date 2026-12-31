from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

import pytest
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule

from orchestra.canon.types import JsonObject
from orchestra.stage.deliver import queue_store
from orchestra.tools.git import Git

Status = Literal["pending", "running", "done", "stopped"]
Key = tuple[str, str]

STATUSES: tuple[Status, ...] = ("pending", "running", "done", "stopped")
FINISHED: tuple[Status, ...] = ("done", "stopped")
KEYS = st.tuples(st.sampled_from(("phase", "milestone")), st.sampled_from(("one", "two")))


class Interrupted(Exception):
    pass


def entry(key: Key) -> JsonObject:
    return {"kind": key[0], "slug": key[1], "status": "pending", "crashes": 0}


class QueueMachine(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.temporary = TemporaryDirectory()
        self.repo = Path(self.temporary.name)
        Git(self.repo).run("init", "-q")
        self.root = queue_store.directory(self.repo)
        self.expected: list[tuple[Key, Status]] = []
        self.finished = 0

    def teardown(self) -> None:
        self.temporary.cleanup()

    @rule(key=KEYS, data=st.data())
    def insert(self, key: Key, data: st.DataObject) -> None:
        if any(queued == key for queued, _ in self.expected):
            return
        slot = data.draw(st.integers(min_value=0, max_value=len(self.expected)))
        with queue_store.edit(self.root) as items:
            items.insert(slot, entry(key))
        self.expected.insert(slot, (key, "pending"))

    @precondition(lambda self: bool(self.expected))
    @rule(data=st.data(), status=st.sampled_from(STATUSES))
    def change_status(self, data: st.DataObject, status: Status) -> None:
        index = data.draw(st.integers(min_value=0, max_value=len(self.expected) - 1))
        key, previous = self.expected[index]
        with queue_store.edit(self.root) as items:
            items[index]["status"] = status
        self.expected[index] = (key, status)
        self.finished += status in FINISHED and previous not in FINISHED

    @precondition(lambda self: bool(self.expected))
    @rule(data=st.data())
    def remove_a_queued_item(self, data: st.DataObject) -> None:
        self.remove(data.draw(st.sampled_from([key for key, _ in self.expected])))

    @rule(key=KEYS)
    def remove_any_item(self, key: Key) -> None:
        self.remove(key)

    def remove(self, key: Key) -> None:
        kind, slug = key
        status = dict(self.expected).get(key)
        if status is None or status == "running":
            with pytest.raises(ValueError, match="is running" if status else "is not queued"):
                queue_store.remove(self.repo, slug, phase=kind == "phase")
            return
        assert queue_store.remove(self.repo, slug, phase=kind == "phase") == 1
        self.expected.remove((key, status))

    @rule()
    def remove_finished(self) -> None:
        kept = [item for item in self.expected if item[1] not in FINISHED]
        assert queue_store.remove(self.repo, finished=True) == len(self.expected) - len(kept)
        self.expected = kept

    @rule(status=st.sampled_from(STATUSES))
    def interrupt_an_edit(self, status: Status) -> None:
        with pytest.raises(Interrupted), queue_store.edit(self.root) as items:
            for item in items:
                item["status"] = status
            items.append(entry(("phase", "lost")))
            raise Interrupted

    @invariant()
    def file_matches_every_completed_edit(self) -> None:
        state = queue_store.state(self.root)
        assert [(queue_store.key(item), item["status"]) for item in state.items] == self.expected
        assert state.finished == self.finished


TestQueue = QueueMachine.TestCase
TestQueue.settings = settings(max_examples=50, stateful_step_count=30, deadline=None)
