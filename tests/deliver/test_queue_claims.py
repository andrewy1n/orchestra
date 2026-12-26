from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from orchestra.score.planning.touches import pattern_for
from orchestra.stage.deliver.milestone import Stopped
from orchestra.stage.deliver.queue_claims import Claims, Gate


def test_claim_order_includes_waiting_claims() -> None:
    claims = Claims()
    first_wait = Event()
    second_wait = Event()
    first_entered = Event()
    first_release = Event()
    patterns = {
        "active": ("a",),
        "first": ("a", "b"),
        "second": ("b",),
        "free": ("c",),
    }

    def gate(event: Callable[[str], None]) -> Gate:
        return Gate(claims, lambda phase: tuple(map(pattern_for, patterns[phase])), event)

    active, free = gate(lambda message: None), gate(lambda message: None)
    messages: list[str] = []

    def record(message: str, signal: Event) -> None:
        messages.append(message)
        signal.set()

    first = gate(lambda message: record(message, first_wait))
    second = gate(lambda message: record(message, second_wait))
    active.hold("active")

    def first_job() -> None:
        first.hold("first")
        try:
            first_entered.set()
            assert first_release.wait(5)
        finally:
            first.release()

    with ThreadPoolExecutor(max_workers=2) as pool:
        try:
            earlier = pool.submit(first_job)
            assert first_wait.wait(5)
            later = pool.submit(second.hold, "second")
            assert second_wait.wait(5)
            free.hold("free")
            free.release()
            active.release()
            assert first_entered.wait(5)
            assert not later.done()
            first_release.set()
            earlier.result(5)
            later.result(5)
        finally:
            first_release.set()
            claims.stop()
    second.release()
    second.release()
    assert messages == [
        "first: held by overlapping phase active",
        "second: held by overlapping phase first",
    ]


def test_stop_wakes_an_overlapping_claim() -> None:
    claims = Claims()
    waiting = Event()
    first = Gate(claims, lambda phase: (pattern_for("module.py"),), lambda message: None)
    second = Gate(claims, lambda phase: (pattern_for("**"),), lambda message: waiting.set())
    first.hold("first")
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(second.hold, "second")
        try:
            assert waiting.wait(5)
        finally:
            claims.stop()
        with pytest.raises(Stopped) as stopped:
            future.result(5)
    assert stopped.value.result.reason == "queue-stopped"
    first.release()
    second.release()
    assert claims.claims == []
