"""Refuse a phase that is not ready, and prepare the worktree of one that is."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from orchestra.canon.agent_config import AgentSettings, load_agent_settings
from orchestra.canon.errors import RecordShapeError
from orchestra.canon.project import Project
from orchestra.conductor.landing.landing import LandingPlace, landing_place
from orchestra.conductor.phases.progress.blueprint_check import blueprint_problems
from orchestra.conductor.phases.progress.close import CloseError
from orchestra.score.lookups import live_work_items
from orchestra.score.planning.artifacts import ArtifactError
from orchestra.score.planning.blueprint import (
    Blueprint,
    current_blueprint,
    current_blueprint_record,
)
from orchestra.score.planning.phase import Phase, current_phase_model
from orchestra.score.planning.work_item import WorkItem, read_work_item
from orchestra.stage.deliver.routing import can_serve, task_route
from orchestra.tools.git import Git


class Refused(RuntimeError):
    """The phase is not ready; no store record was written."""


@dataclass(frozen=True)
class Ready:
    phase: Phase
    blueprint: Blueprint
    place: LandingPlace
    agents: AgentSettings


def _prepare_worktree(place: LandingPlace) -> None:
    git = Git(place.repo)
    if place.worktree.is_dir():
        branch = Git(place.worktree).current_branch()
        if branch != place.branch:
            raise Refused(f"worktree {place.worktree} is on {branch}, not {place.branch}")
        return
    if git.branch_tip(place.branch) is None:
        git.create_branch(place.branch, place.base)
    git.add_worktree(place.worktree, place.branch)


def _route_problem(agents: AgentSettings, item: WorkItem) -> str:
    if item.profile is not None and item.profile not in agents.profiles:
        return f"task {item.subject} names an undefined profile: {item.profile}"
    route = task_route(agents, item)
    if can_serve(agents, route):
        return ""
    wanted = [f"needs {', '.join(sorted(route.needs))}"] if route.needs else []
    profile = agents.profiles.get(item.profile) if item.profile else None
    if profile is not None and profile.min_context is not None:
        wanted.append(f"min_context {profile.min_context} of profile {item.profile}")
    return f"task {item.subject}: no runner of its route meets {' and '.join(wanted)}"


def prepare(project: Project, repo: Path, slug: str) -> Ready:
    records = project.records()
    phase = current_phase_model(slug, records)
    if phase is None:
        raise Refused(f"phase {slug!r} not found")
    if current_blueprint_record(records, slug) is None:
        raise Refused(f"phase {slug!r} has no active score:blueprint; run `plan {slug}` first")
    items = live_work_items(slug, records)
    if not items:
        raise Refused(f"phase {slug!r} has no work items; run `plan {slug}` first")
    place = landing_place(phase, repo)
    if place is None:
        raise Refused(f"phase {slug!r} has no ## Landing section; run `align` to add it")
    _prepare_worktree(place)
    try:
        problems = blueprint_problems(records, slug, place.worktree)
        blueprint = None if problems else current_blueprint(records, slug)
    except (ArtifactError, CloseError, RecordShapeError) as exc:
        raise Refused(f"blueprint check failed: {exc}") from exc
    if blueprint is None:
        raise Refused("blueprint check failed:\n" + "\n".join(problems))
    agents = load_agent_settings(place.worktree, place.repo)
    open_items = [item for item in map(read_work_item, items) if item.lifecycle_state != "done"]
    if unroutable := [found for item in open_items if (found := _route_problem(agents, item))]:
        raise Refused("runner check failed:\n" + "\n".join(unroutable))
    return Ready(phase, blueprint, place, agents)
