"""Product areas with the ideas filed under them."""

from __future__ import annotations

from dataclasses import dataclass, field

from orchestra.canon.project import Project
from orchestra.composer.records import (
    AREA,
    IDEA,
    PLACEMENT,
    Area,
    current_placements,
    home_area,
    idea_state,
    is_retired_area,
    read_area,
    read_idea,
)
from orchestra.score.facts.detail_facts import PHASE_TYPE
from orchestra.score.lookups import current_phases
from orchestra.views.read.records import list_records, live_records, recorded_at

SHOWN_STATUSES = ("open", "promoted", "dismissed")


@dataclass(frozen=True)
class AreaIdea:
    subject: str
    text: str
    status: str
    area: str
    effort: str
    phase: str
    kind: str
    labels: list[str]
    state: str
    dismissed_reason: str
    replaced_by: str


@dataclass(frozen=True)
class AreaView:
    subject: str
    title: str
    scope: str
    icon: str
    open_count: int
    ideas: list[AreaIdea] = field(default_factory=list)


def active_areas(target: Project) -> list[Area]:
    return sorted(
        (
            read_area(record)
            for record in live_records(list_records(target, AREA))
            if not is_retired_area(record)
        ),
        key=lambda area: area.subject,
    )


def load_areas(target: Project) -> list[AreaView]:
    areas = active_areas(target)
    if not areas:
        return []
    ideas = sorted(
        (
            (recorded_at(record), idea)
            for record in live_records(list_records(target, IDEA))
            if (idea := read_idea(record)).status in SHOWN_STATUSES
        ),
        key=lambda entry: (
            entry[1].status == "dismissed",
            entry[1].status != "open",
            entry[0],
            entry[1].subject,
        ),
    )
    phases = {
        subject: record["lifecycle_state"]
        for subject, record in current_phases(list_records(target, PHASE_TYPE)).items()
    }
    placed = current_placements(live_records(list_records(target, PLACEMENT)))
    views: list[AreaView] = []
    for area in areas:
        listed = [
            AreaIdea(
                subject=idea.subject,
                text=idea.text,
                status=idea.status,
                area=idea.area,
                effort=idea.effort,
                phase=idea.phase,
                kind=idea.kind,
                labels=list(idea.labels),
                state=idea_state(idea, phases.get(idea.phase)),
                dismissed_reason=idea.dismissed_reason,
                replaced_by=idea.replaced_by,
            )
            for _, idea in ideas
            if home_area(idea, placed) == area.subject
        ]
        views.append(
            AreaView(
                subject=area.subject,
                title=area.title,
                scope=area.scope,
                icon=area.icon,
                open_count=sum(idea.status == "open" for idea in listed),
                ideas=listed,
            )
        )
    return views
