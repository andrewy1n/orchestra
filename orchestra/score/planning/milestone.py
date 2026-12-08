from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from orchestra.canon import record_payload
from orchestra.canon.errors import StoreError
from orchestra.canon.payload_view import payload_field_equals
from orchestra.canon.sections import body_section, body_subsections
from orchestra.canon.types import Record
from orchestra.score.lookups import current_phases, current_version
from orchestra.score.planning.phase import Phase, read_phase

_CLOSED_STATES = frozenset({"done", "withdrawn"})
_BULLET = re.compile(r"^[-*][ \t]+(?:\[[ xX]\][ \t]+)?(.*)$")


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


def _bullets(text: str) -> tuple[str, ...]:
    found: list[list[str]] = []
    open_bullet = False
    for line in text.splitlines():
        bullet = _BULLET.match(line)
        if bullet is not None:
            found.append([bullet.group(1)])
            open_bullet = True
        elif open_bullet and line[:1].isspace() and line.strip():
            found[-1].append(line)
        else:
            open_bullet = False
    return tuple(" ".join(" ".join(parts).split()) for parts in found)


def _met_criteria(phase: Phase) -> tuple[str, ...]:
    outcome = body_section(phase.body, "Outcome")
    return _bullets(body_subsections(outcome).get("Met exit criteria", ""))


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
        met = {text for phase in phases for text in _met_criteria(phase)}
        criteria = tuple(
            Criterion(text, text in met)
            for text in _bullets(body_section(milestone.get("body") or "", "Exit criteria"))
        )
    return MilestoneReport(closing.milestone, later, criteria)
