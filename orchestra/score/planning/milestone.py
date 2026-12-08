from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from orchestra.canon import record_payload
from orchestra.canon.errors import StoreError
from orchestra.canon.payload_view import payload_field_equals
from orchestra.canon.sections import body_section, body_subsections
from orchestra.canon.types import Record
from orchestra.score.lookups import current_phases, current_version
from orchestra.score.planning.phase import Phase, read_phase

_CLOSED_STATES = frozenset({"done", "withdrawn"})
_LIST_ITEM = re.compile(r"^(?:[-*+]|\d+[.)])[ \t]+(?:\[[ xX]\][ \t]+)?(.*)$")


@dataclass(frozen=True)
class MilestoneFacts:
    id: str
    subject: str
    title: str
    ordinal: int


def milestone_facts(record: Record) -> MilestoneFacts:
    payload = record_payload(record)
    title = payload.get("title")
    ordinal = payload.get("ordinal")
    return MilestoneFacts(
        id=record["id"],
        subject=record["subject"],
        title=title if isinstance(title, str) and title else record["subject"],
        ordinal=ordinal if type(ordinal) is int else 0,
    )


def milestone_state(phase_states: Sequence[str]) -> str:
    if any(state == "in_progress" for state in phase_states):
        return "in_progress"
    if phase_states and all(state == "done" for state in phase_states):
        return "done"
    return "planned"


@dataclass(frozen=True)
class Criterion:
    text: str
    met: bool


@dataclass(frozen=True)
class MilestoneReport:
    milestone: str
    later_phases: tuple[str, ...]
    exit_criteria: tuple[Criterion, ...]

    @property
    def unmet(self) -> tuple[str, ...]:
        return tuple(item.text for item in self.exit_criteria if not item.met)


def _criteria(text: str) -> tuple[str, ...]:
    """Each list item is one criterion; a section with no list has one per paragraph."""
    items: list[list[str]] = []
    paragraphs: list[list[str]] = []
    block: list[str] | None = None
    for line in text.splitlines():
        found = _LIST_ITEM.match(line)
        if found is not None:
            block = [found.group(1)]
            items.append(block)
        elif not line.strip() or line.startswith("#"):
            block = None
        elif block is not None:
            block.append(line)
        else:
            block = [line]
            paragraphs.append(block)
    return tuple(" ".join(" ".join(parts).split()) for parts in items or paragraphs)


@dataclass(frozen=True)
class PhaseOutcome:
    landed: str
    deviations: str
    deferred: str
    met_exit_criteria: str


def phase_outcome(phase_body: str) -> PhaseOutcome | None:
    outcome = body_section(phase_body, "Outcome")
    if not outcome:
        return None
    parts = body_subsections(outcome)
    return PhaseOutcome(
        landed=parts.get("Landed", ""),
        deviations=parts.get("Deviations", ""),
        deferred=parts.get("Deferred", ""),
        met_exit_criteria=parts.get("Met exit criteria", ""),
    )


def exit_criteria(milestone_body: str, phase_bodies: Iterable[str]) -> tuple[Criterion, ...]:
    """Met means that a given phase Outcome repeats the text; leave withdrawn phases out."""
    met = {
        text
        for outcome in map(phase_outcome, phase_bodies)
        if outcome is not None
        for text in _criteria(outcome.met_exit_criteria)
    }
    return tuple(
        Criterion(text, text in met)
        for text in _criteria(body_section(milestone_body, "Exit criteria"))
    )


def milestone_report(records: Sequence[Record], closing: Phase) -> MilestoneReport | None:
    """The milestone as it stands once `closing` is done; criteria appear after its last phase."""
    if closing.milestone is None:
        return None
    milestone = current_version("score:milestone", closing.milestone, records)
    if milestone is None:
        raise StoreError(f"unknown record: no score:milestone with subject {closing.milestone!r}")
    phases = [
        read_phase(record)
        for record in current_phases(records).values()
        if payload_field_equals(record, "milestone", closing.milestone)
    ]
    open_phases = sorted(
        (
            phase
            for phase in phases
            if phase.subject != closing.subject
            and phase.record["lifecycle_state"] not in _CLOSED_STATES
        ),
        key=lambda phase: (phase.ordinal, phase.subject),
    )
    later = tuple(phase.subject for phase in open_phases if phase.ordinal > closing.ordinal)
    criteria: tuple[Criterion, ...] = ()
    if not open_phases:
        criteria = exit_criteria(
            milestone.get("body") or "",
            (phase.body for phase in phases if phase.record["lifecycle_state"] != "withdrawn"),
        )
    return MilestoneReport(closing.milestone, later, criteria)
