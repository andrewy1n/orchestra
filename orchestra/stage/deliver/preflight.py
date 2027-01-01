"""Refuse a phase that is not ready, and prepare the worktree of one that is."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from orchestra.canon.errors import RecordShapeError
from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.conductor.landing.landing import (
    Landing,
    LandingPlace,
    LandingPlaceError,
    latest_landing,
    phase_place,
    update_milestone_branch,
)
from orchestra.conductor.landing.worktree_setup import WorktreeSetupError, add_worktree
from orchestra.conductor.phases.progress.blueprint_check import blueprint_problems
from orchestra.conductor.phases.progress.close import CloseError
from orchestra.conductor.verification.repair_proof import runner_problem, start_problems
from orchestra.config.agent_config import (
    AgentSettings,
    load_agent_settings,
    load_agent_settings_at_revision,
)
from orchestra.config.project_config import (
    ProjectConfig,
    ProjectConfigError,
    load_project_config,
    load_project_config_at_revision,
)
from orchestra.config.resolve import ResolvedSettings
from orchestra.config.runner_config import load_check_routing
from orchestra.score.lookups import live_work_items
from orchestra.score.planning.artifacts import ArtifactError
from orchestra.score.planning.blueprint import (
    Blueprint,
    current_blueprint,
    current_blueprint_record,
)
from orchestra.score.planning.phase import Phase, current_phase_model
from orchestra.score.planning.repair import linked_repairs
from orchestra.score.planning.work_item import WorkItem, read_work_item
from orchestra.stage.deliver.routing import NO_FLAGS, RunnerFlags, can_serve, task_route
from orchestra.stage.deliver.saved_settings import (
    SavedSettingsError,
    load_saved,
    phase_settings,
)
from orchestra.tools.errors import OrchestraError, ToolError
from orchestra.tools.git import Git
from orchestra.tools.sandbox import probe_sandbox
from orchestra.tuner.meta.runner import meta_runner
from orchestra.tuner.selection.coverage_map import MAP_FILENAME, read_coverage_map
from orchestra.tuner.selection.coverage_map_fetch import CoverageMapFetchError, fetch_coverage_map
from orchestra.tuner.selection.settings import (
    PLUGIN_ID,
    base_branch,
    max_map_age_days,
    schedule_workflow,
)


class Refused(OrchestraError, RuntimeError):
    """The phase is not ready; no store record was written."""


@dataclass(frozen=True)
class Ready:
    phase: Phase
    blueprint: Blueprint
    place: LandingPlace
    resolved: ResolvedSettings
    saved: bool = False

    @property
    def agents(self) -> AgentSettings:
        return self.resolved.agents


@dataclass(frozen=True)
class Merging:
    """A phase whose published pull request can be merged and whose merge evidence is configured."""

    place: LandingPlace
    landing: Landing
    config: ProjectConfig


def merging(project: Project, repo: Path, phase: str) -> Merging | None:
    records = project.records()
    current = current_phase_model(phase, records)
    landing = latest_landing(records, phase)
    if (
        current is None
        or landing is None
        or not landing.published
        or not landing.number
        or not landing.head_sha
    ):
        return None
    try:
        place = phase_place(current, repo)
    except LandingPlaceError as error:
        raise Refused(f"{error}; run `align` to add it") from error
    config = load_project_config_at_revision(place.repo, landing.head_sha)
    if config.merge_evidence_adapter is None:
        return None
    return Merging(place, landing, config)


def _prepare_worktree(place: LandingPlace) -> None:
    git = Git(place.repo)
    if place.worktree.is_dir():
        branch = Git(place.worktree).current_branch()
        if branch != place.branch:
            raise Refused(f"worktree {place.worktree} is on {branch}, not {place.branch}")
        return
    if git.branch_tip(place.branch) is None:
        if problem := update_milestone_branch(place.repo, place.base):
            raise Refused(problem)
        git.create_branch(place.branch, place.base)
    try:
        add_worktree(place.repo, place.worktree, place.branch)
    except (WorktreeSetupError, ToolError) as error:
        raise Refused(str(error)) from error


def _revision_for(place: LandingPlace) -> str:
    return place.branch if Git(place.repo).branch_tip(place.branch) else place.base


def _saved_agents(place: LandingPlace, phase: str, refresh: bool) -> AgentSettings | None:
    if refresh:
        return None
    try:
        saved = load_saved(place.repo, phase)
    except SavedSettingsError as error:
        raise Refused(str(error)) from error
    return None if saved is None else saved.agents


def _check_runner_names(place: LandingPlace, flags: RunnerFlags, phase: str, refresh: bool) -> None:
    if not flags.names():
        if not refresh:
            try:
                load_saved(place.repo, phase)
            except SavedSettingsError as error:
                raise Refused(str(error)) from error
        return
    agents = _saved_agents(place, phase, refresh)
    if agents is None:
        if place.worktree.is_dir():
            agents = load_agent_settings(place.worktree, place.repo)
        else:
            agents = load_agent_settings_at_revision(place.repo, _revision_for(place))
    if unknown := [name for name in dict.fromkeys(flags.names()) if name not in agents.runners]:
        raise Refused(
            f"unknown runner: {', '.join(unknown)}; use one of {', '.join(agents.runners)}"
        )


def _route_problem(
    agents: AgentSettings, item: WorkItem, flags: RunnerFlags, *, saved: bool
) -> str:
    if item.profile is not None and item.profile not in agents.profiles:
        message = f"task {item.subject} names an undefined profile: {item.profile}"
        if saved:
            return f"{message}; saved settings are in use; run with --refresh-settings"
        return message
    route = task_route(agents, item)
    if can_serve(agents, route, flags):
        return ""
    wanted = [f"needs {', '.join(sorted(route.needs))}"] if route.needs else []
    profile = agents.profiles.get(item.profile) if item.profile else None
    if profile is not None and profile.min_context is not None:
        wanted.append(f"min_context {profile.min_context} of profile {item.profile}")
    if flags.runner is not None:
        wanted.append(f"--runner {flags.runner}")
    wanted += [f"--exclude {name}" for name in flags.exclude]
    return f"task {item.subject}: no runner of its route meets {' and '.join(wanted)}"


def _map_is_fresh(worktree: Path, commit: str, base: str, max_days: int) -> bool:
    git = Git(worktree)
    tip = git.resolve(base)
    if tip is None:
        return False
    built = int(git.text("show", "-s", "--format=%ct", commit).strip())
    tip_time = int(git.text("show", "-s", "--format=%ct", tip).strip())
    return (tip_time - built) / 86400 <= max_days


def _ensure_coverage_map(project: Project, worktree: Path) -> None:
    """Fetch the coverage map when it is missing or stale. A failed fetch leaves task close to report it."""
    from orchestra.canon.workspace import data_dir

    config = load_project_config(worktree)
    if config.ci.workflows.get("schedule") is None and PLUGIN_ID not in config.verify_config:
        return
    workflow = schedule_workflow(config)
    base = base_branch(config)
    path = data_dir(project) / MAP_FILENAME
    if path.is_file():
        coverage = read_coverage_map(path)
        if _map_is_fresh(worktree, coverage.commit, base, max_map_age_days(config)):
            return
    try:
        fetch_coverage_map(worktree, path.parent, workflow=workflow, branch=base)
    except (CoverageMapFetchError, OSError, ToolError, ValueError):
        return


def _proof_runner_problem(place: LandingPlace) -> str | None:
    if place.worktree.is_dir():
        config = load_project_config(place.worktree)
    else:
        config = load_project_config_at_revision(place.repo, _revision_for(place))
    return runner_problem(meta_runner(config))


def _check_repairs(records: Sequence[Record], phase: Phase, place: LandingPlace) -> None:
    if not phase.repairs:
        return
    try:
        repairs = linked_repairs(phase.repairs, records)
    except (ValueError, RecordShapeError) as error:
        raise Refused(str(error)) from error
    open_repairs = [repair for repair in repairs if repair.resolution is None]
    needs_runner = any(repair.proof == "regression" for repair in open_repairs)
    try:
        problem = _proof_runner_problem(place) if needs_runner else None
    except ValueError as error:
        found = start_problems(open_repairs, f"a pytest runner ({error})")
        raise Refused("linked repairs cannot be proven:\n" + "\n".join(found)) from error
    if problems := start_problems(open_repairs, problem):
        raise Refused("linked repairs cannot be proven:\n" + "\n".join(problems))


def check_flags(
    place: LandingPlace,
    flags: RunnerFlags,
    *,
    phase: str,
    refresh_settings: bool = False,
) -> None:
    if flags.runner is not None and (flags.prefer or flags.exclude):
        raise Refused("--runner cannot be used with --prefer or --exclude")
    _check_runner_names(place, flags, phase, refresh_settings)


def prepare(
    project: Project,
    repo: Path,
    slug: str,
    flags: RunnerFlags = NO_FLAGS,
    *,
    refresh_settings: bool = False,
) -> Ready:
    records = project.records()
    phase = current_phase_model(slug, records)
    if phase is None:
        raise Refused(f"phase {slug!r} not found")
    if current_blueprint_record(records, slug) is None:
        raise Refused(f"phase {slug!r} has no active score:blueprint; run `plan {slug}` first")
    items = live_work_items(slug, records)
    if not items:
        raise Refused(f"phase {slug!r} has no work items; run `plan {slug}` first")
    try:
        place = phase_place(phase, repo)
    except LandingPlaceError as error:
        raise Refused(f"{error}; run `align` to add it") from error
    check_flags(place, flags, phase=slug, refresh_settings=refresh_settings)
    _check_repairs(records, phase, place)
    _prepare_worktree(place)
    try:
        load_check_routing(place.worktree, place.repo)
    except ProjectConfigError as error:
        raise Refused(str(error)) from error
    _ensure_coverage_map(project, place.worktree)
    try:
        problems = blueprint_problems(records, slug, place.worktree, project=project)
        blueprint = None if problems else current_blueprint(records, slug)
    except (ArtifactError, CloseError, RecordShapeError) as exc:
        raise Refused(f"blueprint check failed: {exc}") from exc
    if blueprint is None:
        raise Refused("blueprint check failed:\n" + "\n".join(problems))
    try:
        resolved, saved = phase_settings(
            place.repo,
            slug,
            worktree=place.worktree,
            primary=place.repo,
            refresh=refresh_settings,
        )
    except (ProjectConfigError, SavedSettingsError) as error:
        raise Refused(str(error)) from error
    deliver = resolved.deliver
    if deliver.sandbox == "required":
        probe = probe_sandbox()
        if not probe.available:
            raise Refused(
                f"deliver sandbox is unavailable: {probe.reason}; "
                "set [deliver] sandbox = 'off' to use the legacy guard instead"
            )
        missing = [
            raw for raw in deliver.sandbox_writable_paths if not Path(raw).expanduser().exists()
        ]
        if missing:
            raise Refused(
                f"deliver.sandbox_writable_paths path does not exist: {', '.join(missing)}"
            )
    agents = resolved.agents
    open_items = [item for item in map(read_work_item, items) if item.lifecycle_state != "done"]
    if unroutable := [
        found for item in open_items if (found := _route_problem(agents, item, flags, saved=saved))
    ]:
        raise Refused("runner check failed:\n" + "\n".join(unroutable))
    return Ready(phase, blueprint, place, resolved, saved)
