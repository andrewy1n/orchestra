"""Find the promoted ideas that a phase comes from, and the research they pin."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from orchestra.canon.fields import record_optional_blank_text, record_optional_text_list
from orchestra.canon.lifecycle import is_inactive
from orchestra.canon.sections import body_section_ci
from orchestra.canon.types import Record
from orchestra.score.planning.artifact_records import ARTIFACT_TYPE, latest_revisions

IDEA_TYPE = "composer:idea"
Named = Literal["phase", "milestone"]


@dataclass(frozen=True)
class OriginIdea:
    subject: str
    problem: str
    success: str
    question: str
    pins: tuple[str, ...]
    named: Named
    record: Record


@dataclass(frozen=True)
class MissingPin:
    idea: str
    pin: str
    blocks: bool


@dataclass(frozen=True)
class NewerRevision:
    idea: str
    pin: str
    subject: str
    latest: str


def _when(record: Record) -> datetime:
    return datetime.fromisoformat(record["recorded_at"])


def _origin(record: Record, named: Named) -> OriginIdea:
    body = record.get("body") or ""
    return OriginIdea(
        record["subject"],
        body_section_ci(body, "problem"),
        body_section_ci(body, "success"),
        body_section_ci(body, "question"),
        record_optional_text_list(record, "artifact_pins"),
        named,
        record,
    )


def _promoted(records: Sequence[Record]) -> list[Record]:
    return [
        record
        for record in records
        if record["record_type"] == IDEA_TYPE
        and not is_inactive(record["lifecycle_state"])
        and record_optional_blank_text(record, "status") == "promoted"
    ]


def _oldest_first(found: list[OriginIdea]) -> tuple[OriginIdea, ...]:
    return tuple(sorted(found, key=lambda idea: (_when(idea.record), idea.subject)))


def origin_ideas(
    records: Sequence[Record], phase: str, milestone: str | None
) -> tuple[OriginIdea, ...]:
    """The live promoted ideas that name the phase or its milestone, oldest first."""
    found: list[OriginIdea] = []
    for record in _promoted(records):
        if record_optional_blank_text(record, "phase") == phase:
            found.append(_origin(record, "phase"))
        elif milestone is not None and record_optional_blank_text(record, "milestone") == milestone:
            found.append(_origin(record, "milestone"))
    return _oldest_first(found)


def milestone_origin_ideas(records: Sequence[Record], milestone: str) -> tuple[OriginIdea, ...]:
    """The live promoted ideas that name the milestone, oldest first."""
    return _oldest_first(
        [
            _origin(record, "milestone")
            for record in _promoted(records)
            if record_optional_blank_text(record, "milestone") == milestone
        ]
    )


def origin_pins(ideas: Sequence[OriginIdea]) -> tuple[str, ...]:
    """The distinct pinned revisions of the ideas, in a stable order."""
    return tuple(sorted({pin for idea in ideas for pin in idea.pins}))


def missing_origin_pins(
    ideas: Sequence[OriginIdea],
    blueprint_pins: Sequence[str],
    *,
    blueprint: Record,
    phase: Record,
) -> tuple[MissingPin, ...]:
    """Pins of an origin idea that the blueprint lacks.

    A pin blocks only when the idea and the phase are no newer than the blueprint. A newer
    idea or phase is a later promotion or a changed milestone, which must not stop a plan.
    """
    planned = _when(blueprint)
    missing: list[MissingPin] = []
    for idea in ideas:
        blocks = _when(idea.record) <= planned and _when(phase) <= planned
        missing.extend(
            MissingPin(idea.subject, pin, blocks) for pin in idea.pins if pin not in blueprint_pins
        )
    return tuple(missing)


def newer_revisions(
    records: Sequence[Record], ideas: Sequence[OriginIdea], blueprint_pins: Sequence[str]
) -> tuple[NewerRevision, ...]:
    """Pinned revisions that a later revision of the same artifact has replaced."""
    pins = {pin for idea in ideas for pin in idea.pins} | set(blueprint_pins)
    if not pins:
        return ()
    latest = latest_revisions(records)
    subjects = {
        record["id"]: record["subject"]
        for record in records
        if record["record_type"] == ARTIFACT_TYPE
    }
    owners = {pin: idea.subject for idea in ideas for pin in idea.pins}
    found: list[NewerRevision] = []
    for pin in sorted(pins):
        subject = subjects.get(pin)
        if subject is None or latest[subject][0] == pin:
            continue
        found.append(NewerRevision(owners.get(pin, ""), pin, subject, latest[subject][0]))
    return tuple(found)
