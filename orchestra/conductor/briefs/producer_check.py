from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

from orchestra.conductor.briefs.producers import StageProducers, stage_producers
from orchestra.conductor.briefs.render import Section
from orchestra.conductor.phases.progress.gate_inputs import GateInput
from orchestra.conductor.phases.progress.phase_progress import STAGES

LAND_ADAPTERS = ("github-pr", "none")


class ProducerGapError(ValueError):
    pass


def _label(step: str, stage: str | None) -> str:
    return step if stage is None else f"{step}/{stage}"


def _reachable(gate: GateInput, producers: Mapping[str, StageProducers]) -> frozenset[str]:
    reachable: frozenset[str] = frozenset()
    for step in STAGES[: STAGES.index(gate.stage) + 1]:
        entries = producers.get(step, ())
        names = [stage for stage, _ in entries]
        last = len(entries) - 1
        if step == gate.stage and gate.substage is not None and gate.substage in names:
            last = names.index(gate.substage)
        for position, (stage, types) in enumerate(entries):
            if position <= last or stage is None:
                reachable |= types
    return reachable


def _producing(record_type: str, producers: Mapping[str, StageProducers]) -> str:
    where = [
        _label(step, stage)
        for step, entries in producers.items()
        for stage, types in entries
        if record_type in types
    ]
    return ", ".join(where) if where else "no stage"


def _gaps(
    gates: Mapping[str, GateInput],
    producers: Mapping[str, StageProducers],
    known: Mapping[str, StageProducers],
    adapter: str | None,
) -> list[str]:
    suffix = "" if adapter is None else f" for adapter {adapter}"
    failures: list[str] = []
    for name, gate in gates.items():
        reachable = _reachable(gate, producers)
        failures.extend(
            f"gate {name} reads {record_type} at {_label(gate.stage, gate.substage)}"
            f" with no producer in the same or an earlier stage{suffix};"
            f" producing stage: {_producing(record_type, known)}"
            for record_type in sorted(gate.record_types - reachable)
        )
    return failures


def check_producers(
    gates: Mapping[str, GateInput], producers: Mapping[str, StageProducers]
) -> None:
    failures = _gaps(gates, producers, producers, None)
    if failures:
        raise ProducerGapError("\n".join(failures))


def check_tree_producers(
    gates: Mapping[str, GateInput],
    *,
    adapters: Sequence[str] = LAND_ADAPTERS,
    table: Mapping[str, tuple[Section, ...]] | None = None,
    source: Path | None = None,
) -> None:
    per_adapter = {
        adapter: {
            step: stage_producers(step, adapter=adapter, table=table, source=source)
            for step in STAGES
        }
        for adapter in adapters
    }
    known: dict[str, StageProducers] = {}
    for step in STAGES:
        merged: dict[str | None, frozenset[str]] = {}
        for producers in per_adapter.values():
            for stage, types in producers[step]:
                merged[stage] = merged.get(stage, frozenset()) | types
        known[step] = tuple(merged.items())
    failures: list[str] = []
    for adapter, producers in per_adapter.items():
        failures.extend(_gaps(gates, producers, known, adapter))
    if failures:
        raise ProducerGapError("\n".join(failures))
