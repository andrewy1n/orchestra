from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import islice

from orchestra.canon import record_payload
from orchestra.canon.errors import StoreError
from orchestra.canon.lifecycle import LIVE_STAGED_STATES, OPEN_STAGED_STATES
from orchestra.canon.payload_view import payload_field_equals
from orchestra.canon.sections import body_section, body_subsections
from orchestra.canon.types import Record
from orchestra.score.lookups import (
    current_phases,
    current_version,
    record_order,
    records_of_type,
)
from orchestra.score.planning.effort import record_effort
from orchestra.score.planning.phase import Phase, phase_title, read_phase
from orchestra.score.planning.templates import MILESTONE_GOAL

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
    goal: str

    @property
    def unmet(self) -> tuple[str, ...]:
        return tuple(item.text for item in self.exit_criteria if not item.met)


def section_entries(text: str) -> tuple[str, ...]:
    """Split top-level list items, or paragraphs when there is no list."""
    items: list[list[str]] = []
    paragraphs: list[list[str]] = []
    block: list[str] | None = None
    list_item: list[str] | None = None
    for line in text.splitlines():
        found = _LIST_ITEM.match(line)
        if found is not None:
            block = list_item = [found.group(1)]
            items.append(list_item)
        elif line.startswith("#"):
            block = list_item = None
        elif not line.strip():
            block = None
        elif block is not None:
            block.append(line)
        elif list_item is not None and line[0].isspace():
            block = list_item
            block.append(line)
        else:
            list_item = None
            block = [line]
            paragraphs.append(block)
    entries = tuple(" ".join(" ".join(parts).split()) for parts in items or paragraphs)
    if len(entries) == 1 and entries[0].casefold() in {"none", "none."}:
        return ()
    return tuple(entry for entry in entries if entry)


def milestone_goal(body: str) -> str:
    goal = body_section(body, MILESTONE_GOAL)
    if not goal:
        raise StoreError(f"milestone is missing required section ## {MILESTONE_GOAL}")
    return goal


def current_milestone(subject: str, records: Sequence[Record]) -> Record | None:
    return current_version("score:milestone", subject, records)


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
        for text in section_entries(outcome.met_exit_criteria)
    }
    return tuple(
        Criterion(text, text in met)
        for text in section_entries(body_section(milestone_body, "Exit criteria"))
    )


@dataclass(frozen=True)
class OpenMilestone:
    facts: MilestoneFacts
    done: int
    total: int


def open_milestones(records: Sequence[Record], effort: str) -> tuple[OpenMilestone, ...]:
    """A milestone with all phases done stays open only for a criterion no phase Outcome met."""
    phases = current_phases(records).values()
    subjects = {record["subject"] for record in records_of_type(records, "score:milestone")}
    found: list[OpenMilestone] = []
    for subject in subjects:
        milestone = current_version("score:milestone", subject, records)
        if (
            milestone is None
            or milestone["lifecycle_state"] not in OPEN_STAGED_STATES
            or record_effort(milestone) != effort
        ):
            continue
        members = [
            record
            for record in phases
            if payload_field_equals(record, "milestone", subject)
            and record["lifecycle_state"] in LIVE_STAGED_STATES
        ]
        done = sum(record["lifecycle_state"] == "done" for record in members)
        if members and done == len(members):
            bodies = [record.get("body") or "" for record in members]
            criteria = exit_criteria(milestone.get("body") or "", bodies)
            if not any(map(phase_outcome, bodies)) or all(item.met for item in criteria):
                continue
        found.append(OpenMilestone(milestone_facts(milestone), done, len(members)))
    return tuple(sorted(found, key=lambda item: (item.facts.ordinal, item.facts.subject)))


@dataclass(frozen=True)
class DonePhaseOutcome:
    id: str
    phase: str
    title: str
    outcome: PhaseOutcome


def latest_outcomes(
    records: Sequence[Record], effort: str, limit: int
) -> tuple[DonePhaseOutcome, ...]:
    done = sorted(
        (
            record
            for record in current_phases(records).values()
            if record["lifecycle_state"] == "done" and record_effort(record) == effort
        ),
        key=record_order,
        reverse=True,
    )
    found = (
        DonePhaseOutcome(record["id"], record["subject"], phase_title(record), outcome)
        for record in done
        if (outcome := phase_outcome(record.get("body") or "")) is not None
    )
    return tuple(islice(found, limit))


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
            and phase.record["lifecycle_state"] in OPEN_STAGED_STATES
        ),
        key=lambda phase: (phase.ordinal, phase.subject),
    )
    later = tuple(phase.subject for phase in open_phases if phase.ordinal > closing.ordinal)
    criteria: tuple[Criterion, ...] = ()
    if not open_phases:
        criteria = exit_criteria(
            milestone.get("body") or "",
            (
                phase.body
                for phase in phases
                if phase.record["lifecycle_state"] in LIVE_STAGED_STATES
            ),
        )
    return MilestoneReport(
        closing.milestone,
        later,
        criteria,
        milestone_goal(milestone.get("body") or ""),
    )
