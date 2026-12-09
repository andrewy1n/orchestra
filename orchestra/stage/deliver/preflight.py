"""Refuse a phase that is not ready, and prepare the worktree of one that is."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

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
from orchestra.tools.git import Git


class Refused(RuntimeError):
    """The phase is not ready; no store record was written."""


@dataclass(frozen=True)
class Ready:
    phase: Phase
    blueprint: Blueprint
    place: LandingPlace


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


def prepare(project: Project, repo: Path, slug: str) -> Ready:
    records = project.records()
    phase = current_phase_model(slug, records)
    if phase is None:
        raise Refused(f"phase {slug!r} not found")
    if current_blueprint_record(records, slug) is None:
        raise Refused(f"phase {slug!r} has no active score:blueprint; run `plan {slug}` first")
    if not live_work_items(slug, records):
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
    return Ready(phase, blueprint, place)
