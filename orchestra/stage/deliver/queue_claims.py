"""Coordinate overlapping phase claims inside one queue worker."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from threading import Condition, Event

from orchestra.score.planning.touches import TouchPattern, overlap
from orchestra.stage.deliver.phase_gate import PhaseGate, Stopped


@dataclass(frozen=True, eq=False)
class Claim:
    phase: str
    patterns: tuple[TouchPattern, ...]

    def overlaps(self, other: Claim) -> bool:
        if any(pattern.declaration == "**" for pattern in (*self.patterns, *other.patterns)):
            return True
        return any(overlap(left, right) for left in self.patterns for right in other.patterns)


class Claims:
    def __init__(self, condition: Condition | None = None) -> None:
        self.condition = condition or Condition()
        self.stopped = Event()
        self.claims: list[Claim] = []

    def stop(self) -> None:
        with self.condition:
            self.stopped.set()
            self.condition.notify_all()

    def notify(self) -> None:
        with self.condition:
            self.condition.notify_all()


class Gate(PhaseGate):
    def __init__(
        self,
        claims: Claims,
        patterns: Callable[[str], tuple[TouchPattern, ...]],
        event: Callable[[str], None],
        milestone_stop: Event | None = None,
        queue_stop: Callable[[], bool] = lambda: False,
    ) -> None:
        self._claims = claims
        self._patterns = patterns
        self._event = event
        self._milestone_stop = milestone_stop
        self._queue_stop = queue_stop
        self._claim: Claim | None = None
        self.waited_s = 0.0

    def _stopped(self, phase: str) -> Stopped:
        if self._milestone_stop is not None and self._milestone_stop.is_set():
            return Stopped("queue-stopped", phase, "The milestone stopped while waiting for files.")
        return Stopped("queue-stopped", phase, "The queue stopped while waiting for files.")

    def hold(self, phase: str) -> None:
        claims = self._claims
        if claims.stopped.is_set() or self._queue_stop():
            raise self._stopped(phase)
        if self._milestone_stop is not None and self._milestone_stop.is_set():
            raise self._stopped(phase)
        claim = Claim(phase, self._patterns(phase))
        with claims.condition:
            assert self._claim is None
            self._claim = claim
            claims.claims.append(claim)
            acquired = False
            try:
                reported: set[Claim] = set()
                while not claims.stopped.is_set() and not self._queue_stop():
                    if self._milestone_stop is not None and self._milestone_stop.is_set():
                        raise self._stopped(phase)
                    earlier = claims.claims[: claims.claims.index(claim)]
                    blocker = next((other for other in earlier if claim.overlaps(other)), None)
                    if blocker is None:
                        acquired = True
                        return
                    if blocker not in reported:
                        self._event(f"{phase}: held by overlapping phase {blocker.phase}")
                        reported.add(blocker)
                    started = time.monotonic()
                    try:
                        claims.condition.wait()
                    finally:
                        self.waited_s += time.monotonic() - started
                raise self._stopped(phase)
            finally:
                if not acquired:
                    self.release()

    def release(self) -> None:
        with self._claims.condition:
            if self._claim is not None:
                self._claims.claims.remove(self._claim)
                self._claim = None
                self._claims.condition.notify_all()
