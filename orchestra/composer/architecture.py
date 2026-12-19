from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from orchestra.canon import record_payload
from orchestra.canon.errors import RecordShapeError
from orchestra.canon.fields import optional_text_list
from orchestra.canon.lifecycle import is_inactive
from orchestra.canon.types import Record
from orchestra.composer.records import (
    ARCHITECTURE_DECISION,
    COMPONENT,
    INTERFACE,
    ArchitectureDecision,
    read_architecture_decision,
    read_component,
    read_interface,
)
from orchestra.composer.records import Component as ComponentRecord
from orchestra.composer.records import Interface as InterfaceRecord
from orchestra.score.lookups import latest_record
from orchestra.score.planning.standing_constraint import RECORD_TYPE as STANDING_CONSTRAINT
from orchestra.score.planning.standing_constraint import is_current_constraint

SCOPE_KINDS = ("area", "component", "interface")


class UnknownScopeError(RecordShapeError):
    pass


@dataclass(frozen=True)
class Scope:
    kind: str
    name: str


@dataclass(frozen=True)
class Decision:
    title: str
    rationale: str
    status: str
    enforced_by: tuple[str, ...]


@dataclass(frozen=True)
class Component:
    name: str
    area: str
    responsibility: str
    decisions: tuple[Decision, ...]
    constraints: tuple[str, ...]
    module_prefixes: tuple[str, ...] = ()


@dataclass(frozen=True)
class Interface:
    name: str
    provides: str
    connects: tuple[str, ...]
    decisions: tuple[Decision, ...]
    constraints: tuple[str, ...]


@dataclass(frozen=True)
class Architecture:
    areas: dict[str, tuple[Component, ...]]
    interfaces: tuple[Interface, ...]
    constraints: dict[str, Record]


@dataclass(frozen=True)
class ArchitectureMatch:
    components: tuple[Component, ...]
    interfaces: tuple[Interface, ...]
    decisions: tuple[Decision, ...]
    constraints: tuple[Record, ...]


def _current(records: Sequence[Record], record_type: str) -> list[Record]:
    by_subject: dict[str, list[Record]] = {}
    for record in records:
        if record["record_type"] == record_type and not is_inactive(record["lifecycle_state"]):
            by_subject.setdefault(record["subject"], []).append(record)
    latest = (latest_record(group) for group in by_subject.values())
    return sorted((r for r in latest if r is not None), key=lambda r: r["subject"])


def _require(record: Record, field: str, names: Iterable[str], known: set[str], kind: str) -> None:
    for name in names:
        if name not in known:
            raise RecordShapeError(record["id"], field, f"names missing {kind} {name}")


def _decision(source: ArchitectureDecision, current: set[str]) -> Decision:
    enforced_by = tuple(name for name in source.enforced_by if name in current)
    return Decision(source.title, source.rationale, source.status, enforced_by)


def _constraints_for(
    name: str,
    decisions: Sequence[ArchitectureDecision],
    targets: dict[str, tuple[str, ...]],
) -> tuple[str, ...]:
    names = {constraint for constraint, hit in targets.items() if name in hit}
    for decision in decisions:
        if decision.status == "accepted":
            names.update(name for name in decision.enforced_by if name in targets)
    return tuple(sorted(names))


def _build(records: Sequence[Record]) -> Architecture:
    components = [read_component(r) for r in _current(records, COMPONENT)]
    interfaces = [read_interface(r) for r in _current(records, INTERFACE)]
    decisions = [read_architecture_decision(r) for r in _current(records, ARCHITECTURE_DECISION)]
    constraint_versions = _current(records, STANDING_CONSTRAINT)
    constraint_records = [record for record in constraint_versions if is_current_constraint(record)]

    component_names = {c.name for c in components}
    subject_names = component_names | {i.name for i in interfaces}
    constraint_names = {r["subject"] for r in constraint_records}
    known_constraints = {r["subject"] for r in constraint_versions}

    for interface in interfaces:
        _require(interface.record, "connects", interface.connects, component_names, "component")
    for decision in decisions:
        _require(
            decision.record, "affects", decision.affects, subject_names, "component or interface"
        )
        _require(
            decision.record, "enforced_by", decision.enforced_by, known_constraints, "constraint"
        )
    targets: dict[str, tuple[str, ...]] = {}
    for record in constraint_records:
        hit = optional_text_list(record, record_payload(record), "targets")
        _require(record, "targets", hit, subject_names, "component or interface")
        targets[record["subject"]] = hit

    def affecting(name: str) -> list[ArchitectureDecision]:
        return [d for d in decisions if name in d.affects]

    def component_view(source: ComponentRecord) -> Component:
        hits = affecting(source.name)
        return Component(
            source.name,
            source.area,
            source.responsibility,
            tuple(_decision(d, constraint_names) for d in hits),
            _constraints_for(source.name, hits, targets),
            source.module_prefixes,
        )

    def interface_view(source: InterfaceRecord) -> Interface:
        hits = affecting(source.name)
        return Interface(
            source.name,
            source.provides,
            source.connects,
            tuple(_decision(d, constraint_names) for d in hits),
            _constraints_for(source.name, hits, targets),
        )

    areas: dict[str, list[Component]] = {}
    for component in components:
        areas.setdefault(component.area, []).append(component_view(component))
    return Architecture(
        areas={area: tuple(items) for area, items in sorted(areas.items())},
        interfaces=tuple(interface_view(i) for i in interfaces),
        constraints={r["subject"]: r for r in constraint_records},
    )


def current_architecture(records: Sequence[Record]) -> Architecture:
    return _build(records)


def query_architecture(records: Sequence[Record], scope: Scope | None = None) -> Architecture:
    model = _build(records)
    if scope is None:
        return model
    if scope.kind == "area" and scope.name in model.areas:
        return Architecture({scope.name: model.areas[scope.name]}, (), model.constraints)
    if scope.kind == "component":
        for items in model.areas.values():
            for component in items:
                if component.name == scope.name:
                    return Architecture({component.area: (component,)}, (), model.constraints)
    if scope.kind == "interface":
        for interface in model.interfaces:
            if interface.name == scope.name:
                return Architecture({}, (interface,), model.constraints)
    raise UnknownScopeError(scope.name, "scope", f"names no {scope.kind}")


def _normalize_match_text(value: str) -> str:
    normalized = value.replace("\\", "/")
    if normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized.strip("/")


def _module_candidates(path: str) -> tuple[str, ...]:
    module_path = path[:-3] if path.endswith(".py") else path
    parts = module_path.split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    candidates = [".".join(parts)]
    if len(parts) > 1 and parts[0] == "src":
        candidates.append(".".join(parts[1:]))
    return tuple(candidates)


def path_matches_prefix(path: str, prefix: str) -> bool:
    norm_path = _normalize_match_text(path)
    norm_prefix = _normalize_match_text(prefix)
    if not norm_path or not norm_prefix:
        return False
    if norm_path == norm_prefix or norm_path.startswith(f"{norm_prefix}/"):
        return True
    if "/" in norm_prefix:
        return False
    return any(
        candidate == norm_prefix or candidate.startswith(f"{norm_prefix}.")
        for candidate in _module_candidates(norm_path)
    )


def _decisions_for(
    components: Sequence[Component], interfaces: Sequence[Interface]
) -> tuple[Decision, ...]:
    by_title: dict[str, Decision] = {}
    for component in components:
        for decision in component.decisions:
            by_title.setdefault(decision.title, decision)
    for interface in interfaces:
        for decision in interface.decisions:
            by_title.setdefault(decision.title, decision)
    return tuple(by_title[title] for title in sorted(by_title))


def _constraints_for_match(
    components: Sequence[Component],
    interfaces: Sequence[Interface],
    by_name: dict[str, Record],
) -> tuple[Record, ...]:
    names: set[str] = set()
    for component in components:
        names.update(component.constraints)
    for interface in interfaces:
        names.update(interface.constraints)
    selected = [by_name[name] for name in names if name in by_name]
    return tuple(sorted(selected, key=lambda record: record["subject"]))


def match_architecture_for_paths(
    records: Sequence[Record], paths: Sequence[str]
) -> ArchitectureMatch:
    if not paths:
        return ArchitectureMatch((), (), (), ())
    model = _build(records)
    matched = tuple(
        sorted(
            (
                component
                for components in model.areas.values()
                for component in components
                if any(
                    path_matches_prefix(path, prefix)
                    for path in paths
                    for prefix in component.module_prefixes
                )
            ),
            key=lambda component: component.name,
        )
    )
    if not matched:
        return ArchitectureMatch((), (), (), ())
    matched_names = {component.name for component in matched}
    interfaces = tuple(
        sorted(
            (
                interface
                for interface in model.interfaces
                if any(name in matched_names for name in interface.connects)
            ),
            key=lambda interface: interface.name,
        )
    )
    return ArchitectureMatch(
        components=matched,
        interfaces=interfaces,
        decisions=_decisions_for(matched, interfaces),
        constraints=_constraints_for_match(matched, interfaces, model.constraints),
    )
