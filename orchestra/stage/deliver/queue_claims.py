"""Coordinate overlapping phase claims inside one queue worker."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from threading import Condition, Event

from orchestra.score.planning.touches import TouchPattern, overlap
from orchestra.stage.deliver.milestone import PhaseGate, Stopped


@dataclass(frozen=True, eq=False)
class Claim:
    phase: str
    patterns: tuple[TouchPattern, ...]

    def overlaps(self, other: Claim) -> bool:
        if any(pattern.declaration == "**" for pattern in (*self.patterns, *other.patterns)):
            return True
        return any(overlap(left, right) for left in self.patterns for right in other.patterns)


class Claims:
    def __init__(self) -> None:
        self.condition = Condition()
        self.stopped = Event()
        self.claims: list[Claim] = []

    def stop(self) -> None:
        with self.condition:
            self.stopped.set()
            self.condition.notify_all()


class Gate(PhaseGate):
    def __init__(
        self,
        claims: Claims,
        patterns: Callable[[str], tuple[TouchPattern, ...]],
        event: Callable[[str], None],
    ) -> None:
        self._claims = claims
        self._patterns = patterns
        self._event = event
        self._claim: Claim | None = None

    def hold(self, phase: str) -> None:
        claims = self._claims
        stopped = Stopped("queue-stopped", phase, "The queue stopped while waiting for files.")
        if claims.stopped.is_set():
            raise stopped
        claim = Claim(phase, self._patterns(phase))
        with claims.condition:
            assert self._claim is None
            self._claim = claim
            claims.claims.append(claim)
            acquired = False
            try:
                reported: set[Claim] = set()
                while not claims.stopped.is_set():
                    earlier = claims.claims[: claims.claims.index(claim)]
                    blocker = next((other for other in earlier if claim.overlaps(other)), None)
                    if blocker is None:
                        acquired = True
                        return
                    if blocker not in reported:
                        self._event(f"{phase}: held by overlapping phase {blocker.phase}")
                        reported.add(blocker)
                    claims.condition.wait()
                raise stopped
            finally:
                if not acquired:
                    self.release()

    def release(self) -> None:
        with self._claims.condition:
            if self._claim is not None:
                self._claims.claims.remove(self._claim)
                self._claim = None
                self._claims.condition.notify_all()
