"""Read model for the Ideas screen and the idea page."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, get_args

from dashboard.backend.areas import active_areas
from orchestra.canon.lifecycle import is_inactive
from orchestra.canon.payload_view import payload_field
from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.composer.idea import DISMISS_REASONS, REPLACEMENT_REASONS
from orchestra.composer.records import (
    AREA,
    IDEA,
    PLACEMENT,
    Idea,
    IdeaStage,
    current_placements,
    home_area,
    idea_stage,
    idea_state,
    idea_target_lifecycle,
    read_area,
    read_idea,
)
from orchestra.score.lookups import current_phases
from orchestra.score.planning.artifact_records import (
    ARTIFACT_TYPE,
    BrokenArtifactChain,
    artifact_chains,
)
from orchestra.score.planning.milestone import current_milestone, milestone_facts
from orchestra.score.planning.phase import current_phase_model
from orchestra.tools.hash_route import hash_route
from orchestra.views.read.records import recorded_at
from orchestra.views.read.store import ModelError, ModelNotFoundError, catalog_records

STAGES: tuple[IdeaStage, ...] = get_args(IdeaStage)
STAGE_TITLES: Mapping[IdeaStage, str] = {
    "ready": "Ready to promote",
    "research": "Needs research",
    "rough": "Rough",
    "promoted": "Promoted",
    "answered": "Answered",
    "dismissed": "Dismissed",
}
OPEN_STAGES: tuple[IdeaStage, ...] = ("ready", "research", "rough")
DISMISSAL_LINES = {
    "duplicate": "Duplicate",
    "done-elsewhere": "Done elsewhere",
    "obsolete": "Obsolete",
    "wont-do": "Will not be done",
    "superseded": "Superseded",
}
Action = Literal["promote", "research", "finish"]
WorkKind = Literal["phase", "milestone"]
UNASSIGNED = "Unassigned"


@dataclass(frozen=True)
class IdeaWork:
    kind: WorkKind
    subject: str
    title: str
    state: str
    href: str | None


@dataclass(frozen=True)
class IdeaRow:
    id: str
    subject: str
    title: str
    stage: IdeaStage
    area: str
    area_title: str
    recorded_at: str
    line: str
    work: IdeaWork | None


@dataclass(frozen=True)
class IdeaGroup:
    stage: IdeaStage
    title: str
    open: bool
    ideas: list[IdeaRow]


@dataclass(frozen=True)
class IdeaArea:
    subject: str
    title: str


@dataclass(frozen=True)
class IdeasIndex:
    groups: list[IdeaGroup]
    areas: list[IdeaArea]


@dataclass(frozen=True)
class IdeaResearch:
    revision: str
    subject: str
    title: str
    ordinal: int
    newest_revision: str
    newest_ordinal: int
    href: str
    compare_href: str | None


@dataclass(frozen=True)
class IdeaPrompts:
    promote_phase: str | None
    promote_milestone: str | None
    research: str | None


@dataclass(frozen=True)
class IdeaDetail:
    id: str
    subject: str
    title: str
    stage: IdeaStage
    stage_title: str
    action: Action | None
    area: str
    area_title: str
    labels: list[str]
    recorded_at: str
    problem: str
    success: str
    question: str
    answer: str
    missing: list[str]
    line: str
    research: list[IdeaResearch]
    work: IdeaWork | None
    prompts: IdeaPrompts
    dismiss_reasons: list[str]
    replacement_reasons: list[str]
    can_dismiss: bool
    can_edit: bool
    revision: str
    question_locked: bool
    areas: list[IdeaArea]


def _missing(idea: Idea) -> list[str]:
    return [
        name for name, text in (("Problem", idea.problem), ("Success", idea.success)) if not text
    ]


def _first_line(text: str) -> str:
    return next((line.strip() for line in text.splitlines() if line.strip()), "")


def _work(idea: Idea, stage: IdeaStage, records: Sequence[Record]) -> IdeaWork | None:
    if stage != "promoted" or not (idea.phase or idea.milestone):
        return None
    lifecycle = idea_target_lifecycle(idea, current_phases(records))
    state = idea_state(idea, lifecycle)
    if idea.milestone:
        found = current_milestone(idea.milestone, records)
        if found is None or is_inactive(found["lifecycle_state"]):
            return IdeaWork("milestone", idea.milestone, idea.milestone, state, None)
        effort = payload_field(found, "effort")
        return IdeaWork(
            "milestone",
            idea.milestone,
            milestone_facts(found).title,
            state,
            hash_route("milestone", effort, idea.milestone) if isinstance(effort, str) else None,
        )
    model = current_phase_model(idea.phase, records)
    if model is None:
        return IdeaWork("phase", idea.phase, idea.phase, state, None)
    return IdeaWork(
        "phase",
        idea.phase,
        model.title or idea.phase,
        state,
        hash_route("phase", model.effort, idea.phase),
    )


def _line(idea: Idea, stage: IdeaStage, work: IdeaWork | None) -> str:
    if stage == "ready":
        return "Research done" if idea.artifact_pins else "No research needed"
    if stage == "research":
        return _first_line(idea.question)
    if stage == "rough":
        missing = _missing(idea)
        return "Needs " + " and ".join(
            {"Problem": "a problem", "Success": "a success statement"}[name] for name in missing
        )
    if stage == "promoted":
        return "Became" if work is not None else "Promoted"
    if stage == "answered":
        return _first_line(idea.answer)
    reason = DISMISSAL_LINES.get(idea.dismissed_reason, idea.dismissed_reason or "Dismissed")
    return f"{reason}: {idea.replaced_by}" if idea.replaced_by else reason


def _area_titles(records: Sequence[Record]) -> dict[str, str]:
    return {
        record["subject"]: read_area(record).title
        for record in records
        if record["record_type"] == AREA and not is_inactive(record["lifecycle_state"])
    }


def _area_title(area: str, titles: Mapping[str, str]) -> str:
    if not area:
        return UNASSIGNED
    return titles.get(area, f"{area} (inactive or unavailable)")


def _current_ideas(records: Sequence[Record]) -> list[Record]:
    return [
        record
        for record in records
        if record["record_type"] == IDEA and not is_inactive(record["lifecycle_state"])
    ]


def _row(
    record: Record,
    records: Sequence[Record],
    placements: Mapping[str, str],
    titles: Mapping[str, str],
) -> IdeaRow:
    idea = read_idea(record)
    stage = idea_stage(idea)
    work = _work(idea, stage, records)
    area = home_area(idea, placements)
    return IdeaRow(
        id=record["id"],
        subject=idea.subject,
        title=idea.text,
        stage=stage,
        area=area,
        area_title=_area_title(area, titles),
        recorded_at=recorded_at(record).isoformat(),
        line=_line(idea, stage, work),
        work=work,
    )


def load_ideas(target: Project) -> IdeasIndex:
    records = catalog_records(target)
    placements = current_placements([r for r in records if r["record_type"] == PLACEMENT])
    titles = _area_titles(records)
    rows = [
        _row(record, records, placements, titles)
        for record in sorted(
            sorted(_current_ideas(records), key=lambda r: r["subject"]),
            key=recorded_at,
            reverse=True,
        )
    ]
    groups = [
        IdeaGroup(
            stage, STAGE_TITLES[stage], stage in OPEN_STAGES, [r for r in rows if r.stage == stage]
        )
        for stage in STAGES
    ]
    return IdeasIndex(
        groups=[group for group in groups if group.ideas],
        areas=[IdeaArea(area.subject, area.title) for area in active_areas(target)],
    )


def _find(records: Sequence[Record], reference: str) -> Record:
    """The current idea for a subject, or for the id of any earlier version."""
    ideas = _current_ideas(records)
    for record in ideas:
        if record["subject"] == reference:
            return record
    subjects = {
        record["subject"]
        for record in records
        if record["record_type"] == IDEA and record["id"] == reference
    }
    for record in ideas:
        if record["subject"] in subjects:
            return record
    raise ModelNotFoundError(f"idea {reference} not found")


def idea_subject(target: Project, reference: str) -> str:
    return _find(catalog_records(target), reference)["subject"]


def _research(records: Sequence[Record], idea: Idea) -> list[IdeaResearch]:
    if not idea.artifact_pins:
        return []
    try:
        chains = artifact_chains(records)
    except BrokenArtifactChain as exc:
        raise ModelError(str(exc)) from exc
    located = {
        revision["id"]: (subject, number, revision)
        for subject, chain in chains.items()
        for number, revision in enumerate(chain, start=1)
    }
    found: list[IdeaResearch] = []
    for pin in idea.artifact_pins:
        if pin not in located:
            raise ModelError(f"idea {idea.subject} pins {pin}, which is not a {ARTIFACT_TYPE}")
        subject, number, revision = located[pin]
        newest = chains[subject][-1]
        title = payload_field(revision, "title")
        newer = newest["id"] != pin
        found.append(
            IdeaResearch(
                revision=pin,
                subject=subject,
                title=title if isinstance(title, str) and title else subject,
                ordinal=number,
                newest_revision=newest["id"],
                newest_ordinal=len(chains[subject]),
                href=hash_route("artifacts", subject, pin),
                compare_href=hash_route("artifacts", subject, "compare", pin, newest["id"])
                if newer
                else None,
            )
        )
    return found


def _prompts(idea: Idea, stage: IdeaStage) -> IdeaPrompts:
    if stage == "ready":
        base = f"Run align on idea {idea.subject} and promote it to"
        return IdeaPrompts(f"{base} one phase", f"{base} a milestone", None)
    if stage == "research":
        return IdeaPrompts(
            None,
            None,
            f"Research the question of idea {idea.subject}. Publish the answer as an artifact "
            f"and pin it with `orchestra idea research {idea.subject}`.",
        )
    return IdeaPrompts(None, None, None)


ACTIONS: Mapping[IdeaStage, Action] = {
    "ready": "promote",
    "research": "research",
    "rough": "finish",
}


def load_idea(target: Project, reference: str) -> IdeaDetail:
    records = catalog_records(target)
    record = _find(records, reference)
    placements = current_placements([r for r in records if r["record_type"] == PLACEMENT])
    titles = _area_titles(records)
    row = _row(record, records, placements, titles)
    idea = read_idea(record)
    return IdeaDetail(
        id=row.id,
        subject=row.subject,
        title=row.title,
        stage=row.stage,
        stage_title=STAGE_TITLES[row.stage],
        action=ACTIONS.get(row.stage),
        area=row.area,
        area_title=row.area_title,
        labels=list(idea.labels),
        recorded_at=row.recorded_at,
        problem=idea.problem,
        success=idea.success,
        question=idea.question,
        answer=idea.answer,
        missing=_missing(idea) if row.stage == "rough" else [],
        line=row.line,
        research=_research(records, idea),
        work=row.work,
        prompts=_prompts(idea, row.stage),
        dismiss_reasons=list(DISMISS_REASONS),
        replacement_reasons=list(REPLACEMENT_REASONS),
        can_dismiss=row.stage in OPEN_STAGES,
        can_edit=row.stage in OPEN_STAGES,
        revision=record["revision"],
        question_locked=bool(idea.artifact_pins),
        areas=_page_areas(target, row.area, titles),
    )


def _page_areas(target: Project, shown: str, titles: Mapping[str, str]) -> list[IdeaArea]:
    areas = [IdeaArea(area.subject, area.title) for area in active_areas(target)]
    if shown and shown not in {area.subject for area in areas}:
        areas.append(IdeaArea(shown, _area_title(shown, titles)))
    return areas
