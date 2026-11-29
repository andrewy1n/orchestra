from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from orchestra.conductor.phases.progress.phase_progress import Stage


@dataclass(frozen=True)
class GateInput:
    stage: Stage
    record_types: frozenset[str]
    substage: str | None = None


GATE_INPUTS: Mapping[str, GateInput] = {
    "spec": GateInput("spec", frozenset({"score:phase", "score:step-review"})),
    "design": GateInput("design", frozenset({"score:phase", "score:step-review"})),
    "tasks_review": GateInput(
        "tasks",
        frozenset({"score:phase", "score:step-review", "score:work-item", "score:acceptance"}),
    ),
    "plan": GateInput("tasks", frozenset({"score:phase", "score:work-item", "score:acceptance"})),
    "tasks": GateInput(
        "execute",
        frozenset({"score:phase", "score:work-item", "conductor:execution-report"}),
    ),
    "acceptances": GateInput(
        "verify", frozenset({"score:phase", "score:acceptance", "tuner:check-run"}), "analyze"
    ),
    "integration": GateInput(
        "verify", frozenset({"score:phase", "conductor:integration-report"}), "reviewer"
    ),
    "verify": GateInput(
        "verify",
        frozenset(
            {
                "score:phase",
                "score:step-review",
                "score:work-item",
                "score:acceptance",
                "conductor:execution-report",
                "conductor:proof-packet",
                "tuner:check-run",
            }
        ),
        "proof",
    ),
    "landing": GateInput(
        "land",
        frozenset({"score:phase", "conductor:landing", "conductor:proof-packet"}),
        "land",
    ),
    "branch": GateInput(
        "close",
        frozenset(
            {
                "score:phase",
                "score:step-review",
                "score:work-item",
                "score:acceptance",
                "conductor:execution-report",
                "conductor:landing",
                "conductor:proof-packet",
            }
        ),
    ),
    "gates": GateInput("spec", frozenset({"score:phase", "tuner:finding"})),
    "prerequisites": GateInput("spec", frozenset({"score:phase"})),
}
