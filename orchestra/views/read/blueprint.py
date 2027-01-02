"""The blueprint read model of one phase page."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from textwrap import dedent

from orchestra.canon.errors import StoreError
from orchestra.canon.lifecycle import is_inactive
from orchestra.canon.payload_view import payload_field
from orchestra.canon.project import Project
from orchestra.canon.sections import body_subsections
from orchestra.canon.types import Record
from orchestra.conductor.landing.landing import LandingPlaceError, landed_head, phase_place
from orchestra.conductor.phases.progress.phase_progress import PhaseProgress
from orchestra.conductor.verification.evidence.head_evidence import (
    EvidenceIndex,
    phase_checks_at_head,
)
from orchestra.conductor.verification.repair_pass import phase_repair_passes
from orchestra.conductor.verification.requirements import (
    BlueprintRequirementState,
    blueprint_requirement_status,
)
from orchestra.score.planning.artifact_records import ARTIFACT_TYPE, FORMATS, latest_revisions
from orchestra.score.planning.blueprint import Blueprint, current_blueprint, requirement_entries
from orchestra.score.planning.milestone import PhaseOutcome, phase_outcome
from orchestra.score.planning.phase import Phase
from orchestra.tools import Git
from orchestra.views.read.task import CheckRun, TaskRow, check_from


@dataclass(frozen=True)
class RequirementEntry:
    id: str
    text: str
    proof_intent: str
    status: BlueprintRequirementState | None
    work_items: tuple[str, ...]


@dataclass(frozen=True)
class Wave:
    wave: int | None
    work_items: tuple[str, ...]


@dataclass(frozen=True)
class HeadCheck:
    name: str
    run: CheckRun


@dataclass(frozen=True)
class RepairRound:
    round: int
    outcome: str
    base_revision: str
    result_revision: str
    lanes: tuple[str, ...]
    duration_s: float | None
    before: tuple[HeadCheck, ...]
    after: tuple[HeadCheck, ...]


@dataclass(frozen=True)
class ArtifactPin:
    revision: str
    subject: str
    title: str
    format: str
    latest_revision: str
    latest_ordinal: int


@dataclass(frozen=True)
class PhaseBlueprint:
    requirements: tuple[RequirementEntry, ...]
    non_goals: str
    diagrams: tuple[str, ...]
    implementation_plan: str
    artifacts: tuple[str, ...]
    artifact_pins: tuple[ArtifactPin, ...]
    waves: tuple[Wave, ...]
    repair_rounds: tuple[RepairRound, ...]
    checks_revision: str | None
    checks: tuple[HeadCheck, ...]
    outcome: PhaseOutcome | None


_MERMAID_FENCE = re.compile(
    r"^[ \t]*```mermaid[ \t]*\n(.*?)^[ \t]*```[ \t]*$", re.MULTILINE | re.DOTALL
)


_ARTIFACT_SUFFIXES = {"markdown": "md", "mermaid": "mmd", "text": "txt"}


def artifact_locator(record: Record) -> str | None:
    format_name = payload_field(record, "format")
    if not isinstance(format_name, str) or format_name not in FORMATS:
        return None
    return f"{record['id']}.{_ARTIFACT_SUFFIXES.get(format_name, format_name)}"


def _artifact_locators(blueprint: Blueprint, records: Sequence[Record]) -> tuple[str, ...]:
    if not blueprint.artifact_pins:
        return blueprint.artifacts
    revisions = {
        record["id"]: record
        for record in records
        if record["record_type"] == ARTIFACT_TYPE and record["id"] in blueprint.artifact_pins
    }
    locators: list[str] = []
    for pin in blueprint.artifact_pins:
        record = revisions.get(pin)
        if record is None:
            raise StoreError(f"{blueprint.phase} pins {pin}, which is not an artifact revision")
        locator = artifact_locator(record)
        if locator is None:
            raise StoreError(f"{blueprint.phase} pins {pin}, which has an unsupported format")
        locators.append(locator)
    return tuple(locators)


def _artifact_pins(blueprint: Blueprint, records: Sequence[Record]) -> tuple[ArtifactPin, ...]:
    if not blueprint.artifact_pins:
        return ()
    revisions = {
        record["id"]: record for record in records if record["record_type"] == ARTIFACT_TYPE
    }
    latest = latest_revisions(records)
    pins: list[ArtifactPin] = []
    for pin in blueprint.artifact_pins:
        record = revisions[pin]
        title = payload_field(record, "title")
        format_name = payload_field(record, "format")
        if not isinstance(title, str) or not isinstance(format_name, str):
            raise StoreError(f"{blueprint.phase} pins {pin}, which has no title or format")
        subject = record["subject"]
        pins.append(ArtifactPin(pin, subject, title, format_name, *latest[subject]))
    return tuple(pins)


def _diagrams(contract: str) -> tuple[str, ...]:
    return tuple(dedent(match.group(1)).rstrip("\n") for match in _MERMAID_FENCE.finditer(contract))


def _waves(tasks: Sequence[TaskRow]) -> tuple[Wave, ...]:
    grouped: dict[int | None, list[str]] = {}
    for task in tasks:
        if not is_inactive(task.status):
            grouped.setdefault(task.wave, []).append(task.subject)
    order = sorted(grouped, key=lambda wave: (wave is None, wave or 0))
    return tuple(Wave(wave, tuple(sorted(grouped[wave]))) for wave in order)


def _checks_revision(project: Project, records: Sequence[Record], phase: Phase) -> str | None:
    """The head that the checks are read at, or None when it is unknown."""
    if phase.record["lifecycle_state"] == "done":
        return landed_head(records, phase.subject)
    try:
        place = phase_place(phase, project.project_root)
    # nosemgrep: orchestra.fail-loud-except -- a phase with no landing section has no checked head
    except LandingPlaceError:
        return None
    if place.worktree.is_dir():
        return Git(place.worktree).resolve("HEAD")
    if not place.repo.is_dir():
        return None
    return Git(place.repo).resolve(f"refs/heads/{place.branch}")


def _checks_at(index: EvidenceIndex, phase: Phase, revision: str) -> tuple[HeadCheck, ...]:
    return tuple(
        HeadCheck(name, check_from(run))
        for name, run in phase_checks_at_head(index, phase.subject, phase.effort, revision).items()
    )


def _requirement_texts(contract: str) -> dict[str, str]:
    section = body_subsections(contract).get("Requirements", "")
    return {**requirement_entries(contract), **requirement_entries(section)}


def blueprint_requirement_texts(records: Sequence[Record], phase: str) -> dict[str, str]:
    blueprint = current_blueprint(records, phase)
    return _requirement_texts(blueprint.contract) if blueprint else {}


def phase_blueprint(
    project: Project,
    records: Sequence[Record],
    phase: Phase,
    tasks: Sequence[TaskRow],
    progress: PhaseProgress | None,
) -> PhaseBlueprint | None:
    """The blueprint view of a phase, or None for a phase without a blueprint."""
    blueprint = current_blueprint(records, phase.subject)
    if blueprint is None:
        return None
    subsections = body_subsections(blueprint.contract)
    texts = _requirement_texts(blueprint.contract)
    intents = requirement_entries(subsections.get("Proof intent", ""))
    linked = blueprint_requirement_status(records, phase.subject, proof_holds=lambda: False)
    statuses: dict[str, BlueprintRequirementState] = {
        row.requirement: row.status for row in (progress.requirements if progress else ())
    }
    index = EvidenceIndex(records)
    revision = _checks_revision(project, records, phase)
    return PhaseBlueprint(
        requirements=tuple(
            RequirementEntry(
                requirement,
                texts[requirement],
                intents.get(requirement, ""),
                statuses.get(requirement),
                row.work_items,
            )
            for requirement, row in linked.items()
        ),
        non_goals=subsections.get("Non-goals", ""),
        diagrams=_diagrams(blueprint.contract),
        implementation_plan=blueprint.implementation_plan,
        artifacts=_artifact_locators(blueprint, records),
        artifact_pins=_artifact_pins(blueprint, records),
        waves=_waves(tasks),
        repair_rounds=tuple(
            RepairRound(
                repair.round,
                repair.outcome,
                repair.base_revision,
                repair.result_revision,
                repair.lanes,
                repair.duration_s,
                _checks_at(index, phase, repair.base_revision),
                ()
                if not repair.result_revision
                else _checks_at(index, phase, repair.result_revision),
            )
            for repair in phase_repair_passes(records, phase.subject)
        ),
        checks_revision=revision,
        checks=() if revision is None else _checks_at(index, phase, revision),
        outcome=phase_outcome(phase.body),
    )
