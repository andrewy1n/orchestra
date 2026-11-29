from __future__ import annotations

from collections.abc import Mapping

from orchestra.conductor.phases.progress.gate_inputs import GateInput
from orchestra.conductor.phases.progress.phase_progress import STAGES


class ProducerGapError(ValueError):
    pass


def check_producers(
    gates: Mapping[str, GateInput], producers: Mapping[str, frozenset[str]]
) -> None:
    failures: list[str] = []
    for name, gate in gates.items():
        reachable: frozenset[str] = frozenset()
        for stage in STAGES[: STAGES.index(gate.stage) + 1]:
            reachable |= producers.get(stage, frozenset())
        failures.extend(
            f"gate {name} (stage {gate.stage}) reads {record_type} with no producer in its own or an earlier step"
            for record_type in sorted(gate.record_types - reachable)
        )
    if failures:
        raise ProducerGapError("\n".join(failures))
