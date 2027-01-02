"""Shared milestone result, stop and phase gate types."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from orchestra.canon.types import JsonObject
from orchestra.tools.errors import OrchestraError


@dataclass(frozen=True)
class MilestoneResult:
    result: Literal["ready", "merged", "stopped"]
    reason: str = ""
    phase: str = ""
    detail: str = ""
    url: str = ""
    parallel: int = 1
    peak_active: int = 0
    longest_chain: tuple[str, ...] = ()
    file_waits: dict[str, float] = field(default_factory=dict)
    stops: tuple[JsonObject, ...] = ()

    def to_json(self, run_id: str, duration_s: float) -> JsonObject:
        return {
            "result": self.result,
            "reason": self.reason,
            "phase": self.phase,
            "detail": self.detail,
            "url": self.url,
            "run_id": run_id,
            "duration_s": duration_s,
            "parallel": self.parallel,
            "peak_active": self.peak_active,
            "longest_chain": list(self.longest_chain),
            "file_waits": dict(self.file_waits),
            "stops": [dict(stop) for stop in self.stops],
            "exit_code": {
                "store-failure": 2,
                "crash-limit": 2,
                "cancelled": 2,
            }.get(self.reason, int(self.result == "stopped")),
        }


class Stopped(OrchestraError, RuntimeError):
    result: MilestoneResult

    def __init__(self, reason: str, phase: str, detail: str) -> None:
        super().__init__(detail)
        self.result = MilestoneResult("stopped", reason, phase, detail)


class PhaseGate:
    def hold(self, phase: str) -> None:
        pass

    def release(self) -> None:
        pass


NO_GATE = PhaseGate()
