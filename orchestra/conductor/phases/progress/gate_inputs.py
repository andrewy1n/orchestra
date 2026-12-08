from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from orchestra.conductor.phases.progress.phase_progress import Stage


@dataclass(frozen=True)
class GateInput:
    stage: Stage
    record_types: frozenset[str]


GATE_INPUTS: Mapping[str, GateInput] = {
    "spec": GateInput("plan", frozenset({"score:phase"})),
    "design": GateInput("plan", frozenset({"score:phase"})),
    "tasks_review": GateInput("plan", frozenset({"score:phase", "score:work-item"})),
    "plan": GateInput("plan", frozenset({"score:phase", "score:work-item"})),
    "tasks": GateInput(
        "build",
        frozenset({"score:phase", "score:work-item", "conductor:execution-report"}),
    ),
    "acceptances": GateInput("verify", frozenset({"score:phase", "tuner:check-run"})),
    "integration": GateInput("verify", frozenset({"score:phase"})),
    "verify": GateInput(
        "verify",
        frozenset(
            {
                "score:effort",
                "score:phase",
                "score:work-item",
                "conductor:execution-report",
                "conductor:proof-packet",
                "tuner:check-run",
            }
        ),
    ),
    "landing": GateInput(
        "land",
        frozenset({"score:phase", "conductor:landing", "conductor:proof-packet"}),
    ),
    "branch": GateInput(
        "merge",
        frozenset(
            {
                "score:phase",
                "score:work-item",
                "conductor:execution-report",
                "conductor:landing",
                "conductor:proof-packet",
            }
        ),
    ),
    "gates": GateInput("plan", frozenset({"score:phase", "tuner:finding"})),
    "prerequisites": GateInput("plan", frozenset({"score:phase"})),
}
