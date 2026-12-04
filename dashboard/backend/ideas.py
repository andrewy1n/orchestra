"""Project-wide read model for current open ideas."""

from __future__ import annotations

from dataclasses import dataclass

from dashboard.backend.areas import active_areas
from orchestra.canon.project import Project
from orchestra.composer.records import (
    IDEA,
    PLACEMENT,
    current_placements,
    home_area,
    read_idea,
)
from orchestra.score.planning.effort import EFFORT, current_efforts
from orchestra.views.read.records import list_records, live_records, recorded_at


@dataclass(frozen=True)
class IdeaArea:
    subject: str
    title: str


@dataclass(frozen=True)
class OpenIdea:
    id: str
    subject: str
    text: str
    kind: str
    labels: tuple[str, ...]
    area: str
    effort: str
    backlog_available: bool


@dataclass(frozen=True)
class IdeasIndex:
    ideas: list[OpenIdea]
    areas: list[IdeaArea]


def load_open_ideas(target: Project) -> IdeasIndex:
    areas = [IdeaArea(area.subject, area.title) for area in active_areas(target)]
    known_areas = {area.subject for area in areas}
    placements = current_placements(live_records(list_records(target, PLACEMENT)))
    efforts = current_efforts(list_records(target, EFFORT))
    available = {subject for subject, effort in efforts.items() if effort.status != "closed"}
    records = live_records(list_records(target, IDEA))
    ideas: list[OpenIdea] = []
    for record in sorted(records, key=lambda entry: (recorded_at(entry), entry["subject"])):
        idea = read_idea(record)
        if idea.status != "open":
            continue
        area = home_area(idea, placements)
        ideas.append(
            OpenIdea(
                id=record["id"],
                subject=idea.subject,
                text=idea.text,
                kind=idea.kind,
                labels=idea.labels,
                area=area if area in known_areas else "",
                effort=idea.effort,
                backlog_available=idea.effort in available,
            )
        )
    return IdeasIndex(ideas, areas)
