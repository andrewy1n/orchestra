"""Run the deliver workflow as code; agent jobs do the leaf work."""

from __future__ import annotations

import time
from collections.abc import Callable, Collection
from contextlib import nullcontext
from pathlib import Path
from typing import TextIO

from orchestra.canon.job import refuse_job_write
from orchestra.canon.project import Project
from orchestra.canon.workspace import Workspace
from orchestra.conductor.agents.ledger import Clock, Ledger, ledger_path
from orchestra.conductor.agents.telemetry import RunFlags
from orchestra.conductor.cli.wave_commands import BriefRenderer
from orchestra.conductor.dev.recover import recover_job_environments
from orchestra.conductor.landing.github_pr import github_client
from orchestra.conductor.landing.landing import LandingPlaceError, latest_landing, phase_place
from orchestra.conductor.landing.review_comments import ReviewCommentClient
from orchestra.conductor.verification.evidence.revision import revision_matches
from orchestra.conductor.verification.review.repair_brief import ArchitectureContext
from orchestra.score.planning.phase import current_phase_model
from orchestra.stage.deliver import job, preflight
from orchestra.stage.deliver.build_loop import build
from orchestra.stage.deliver.context import Run
from orchestra.stage.deliver.finish import ClientFor, Delivered, finish
from orchestra.stage.deliver.merge_loop import (
    complete_merge,
    merge_client,
    refresh_ready,
    repository_merge_lock,
)
from orchestra.stage.deliver.merge_loop import merge_loop as run_merge_loop
from orchestra.stage.deliver.progress import Progress, log_directory
from orchestra.stage.deliver.resolve import ResolvedContradiction, resolve_contradiction
from orchestra.stage.deliver.respond import prepare_response, publish_response
from orchestra.stage.deliver.routing import (
    NO_FLAGS,
    AdapterFor,
    Router,
    RunnerFlags,
    Sleep,
    configured_adapter,
)
from orchestra.stage.deliver.saved_settings import (
    SavedSettingsError,
    apply_saved,
    load_saved,
    resolve_current,
    save_resolved,
)
from orchestra.stage.deliver.verify_loop import verify
from orchestra.tools.git import Git

__all__ = [
    "Delivered",
    "ResolvedContradiction",
    "deliver",
    "job",
    "log_directory",
    "prepare_run",
    "resolve_contradiction",
    "respond_to_reviews",
]


def _landed(run: Run) -> Delivered | None:
    landing = latest_landing(run.project.records(), run.phase)
    if landing is None or not landing.published:
        return None
    head = Git(run.ready.place.worktree).head()
    if not revision_matches(landing.head_sha or "", head):
        return None
    if any(item.lifecycle_state != "done" for item in run.items()):
        return None
    return Delivered(landing.url, False)


def prepare_run(
    workspace: Workspace,
    repo: Path,
    phase: str,
    *,
    stream: TextIO,
    render_brief: BriefRenderer,
    architecture_context: ArchitectureContext,
    adapter_for: AdapterFor = configured_adapter,
    clock: Clock = time.time,
    sleep: Sleep = time.sleep,
    flags: RunnerFlags = NO_FLAGS,
    refresh_settings: bool = False,
) -> Run:
    """Run deliver preflight and construct the context used by its drivers."""
    project = workspace.open()
    refuse_job_write(project.store_path)
    ready = preflight.prepare(project, repo, phase, flags, refresh_settings=refresh_settings)
    if refresh_settings or not ready.saved:
        save_resolved(ready.place.repo, phase, ready.resolved)
    settings = ready.resolved.deliver
    progress = Progress(
        log_directory(ready.place.repo, phase), stream, repo=ready.place.repo, phase=phase
    )
    return Run(
        project,
        ready,
        Router(
            ready.agents,
            Ledger(ledger_path(ready.place.repo), clock),
            adapter_for,
            clock,
            sleep=sleep,
            flags=flags,
            progress=progress,
        ),
        settings,
        progress,
        render_brief,
        architecture_context,
        ready.resolved.merge_timeout_s,
    )


def deliver(
    workspace: Workspace,
    repo: Path,
    phase: str,
    *,
    cwd: Path,
    stream: TextIO,
    render_brief: BriefRenderer,
    architecture_context: ArchitectureContext,
    adapter_for: AdapterFor = configured_adapter,
    client_for: ClientFor = github_client,
    clock: Clock = time.time,
    sleep: Sleep = time.sleep,
    flags: RunnerFlags = NO_FLAGS,
    acquire_lock: bool = True,
    auto_merge: bool = True,
    update_ready: bool = False,
    refresh_settings: bool = False,
) -> Delivered:
    """Start at the first unfinished step that the store and git show."""
    project = workspace.open()
    refuse_job_write(project.store_path)
    current = current_phase_model(phase, project.records())
    if current is None:
        raise preflight.Refused(f"phase {phase!r} not found")
    try:
        place = phase_place(current, repo)
    except LandingPlaceError as error:
        raise preflight.Refused(f"{error}; run `align` to add it") from error
    preflight.check_flags(place, flags, phase=phase, refresh_settings=refresh_settings)
    lock_ctx = job.driver_lock(place.repo, phase) if acquire_lock else nullcontext()
    with lock_ctx:
        if resumed := _resume_merged(
            project,
            repo,
            phase,
            stream,
            client_for,
            clock,
            sleep,
            cwd=cwd,
            refresh_settings=refresh_settings,
        ):
            return resumed
        run = prepare_run(
            workspace,
            repo,
            phase,
            stream=stream,
            render_brief=render_brief,
            architecture_context=architecture_context,
            adapter_for=adapter_for,
            clock=clock,
            sleep=sleep,
            flags=flags,
            refresh_settings=refresh_settings,
        )
        opened = False
        try:
            leftovers = recover_job_environments()
            run.progress.open_run(
                RunFlags(prefer=flags.prefer, exclude=flags.exclude, runner=flags.runner)
            )
            opened = True
            if leftovers:
                run.progress.event("preview orphan recovery failed: " + "; ".join(leftovers))
            delivered = _landed(run)
            if delivered is not None:
                run.progress.update_run(stage="finish")
            else:
                phase_record = run.ready.phase.record
                if phase_record["lifecycle_state"] == "planned":
                    run.project.update(
                        phase_record["id"],
                        record_type="score:phase",
                        transition="in_progress",
                        expected_revision=phase_record["revision"],
                    )
                blocker = build(run) or verify(run)
                delivered = finish(run, workspace, client_for, blocker)
            if auto_merge:
                delivered = run_merge_loop(
                    run, workspace, client_for, delivered, cwd=cwd, clock=clock, sleep=sleep
                )
            elif update_ready:
                delivered = refresh_ready(run, workspace, client_for, delivered)
            if delivered.blocked:
                run.progress.finish_run("blocked", delivered.blocker)
            else:
                run.progress.finish_run("done")
            return delivered
        except (Exception, KeyboardInterrupt) as error:
            reason = f"{type(error).__name__}: {error}"
            run.progress.detail("the run stopped", reason)
            if opened:
                run.progress.finish_run("failed", reason)
            raise


def _resume_merged(
    project: Project,
    repo: Path,
    phase: str,
    stream: TextIO,
    client_for: ClientFor,
    clock: Clock,
    sleep: Sleep,
    *,
    cwd: Path,
    refresh_settings: bool = False,
) -> Delivered | None:
    found = preflight.merging(project, repo, phase)
    if found is None:
        return None
    place, landing, config = found.place, found.landing, found.config
    client = merge_client(client_for, place.repo)
    if client.pull_request_details(landing.number).state != "MERGED":
        return None
    with repository_merge_lock(place.repo):
        pull = client.pull_request_details(landing.number)
        if pull.state != "MERGED":
            return None
        worktree = place.worktree if place.worktree.is_dir() else None
        revision = None if worktree is not None else landing.head_sha
        try:
            if refresh_settings:
                resolved = resolve_current(worktree=worktree, primary=place.repo, revision=revision)
                save_resolved(place.repo, phase, resolved)
                settings = resolved.deliver
                merge_timeout_s = resolved.merge_timeout_s
            else:
                saved = load_saved(place.repo, phase)
                if saved is None:
                    resolved = resolve_current(
                        worktree=None, primary=place.repo, revision=landing.head_sha
                    )
                    settings = resolved.deliver
                    merge_timeout_s = resolved.merge_timeout_s
                else:
                    applied = apply_saved(config, saved, "settings.json")
                    settings = applied.deliver
                    merge_timeout_s = applied.merge_timeout_s
        except SavedSettingsError as error:
            raise preflight.Refused(str(error)) from error
        progress = Progress(log_directory(place.repo, phase), stream, repo=place.repo, phase=phase)
        progress.open_run(RunFlags())
        try:
            delivered = complete_merge(
                project,
                place.repo,
                phase,
                settings,
                progress,
                client,
                pull,
                cwd=cwd,
                clock=clock,
                sleep=sleep,
                merge_timeout_s=merge_timeout_s,
            )
        except (Exception, KeyboardInterrupt) as error:
            progress.finish_run("failed", str(error))
            raise
        if delivered.blocked:
            progress.finish_run("blocked", delivered.blocker)
        else:
            progress.finish_run("done")
        return delivered


def respond_to_reviews(
    workspace: Workspace,
    repo: Path,
    phase: str,
    *,
    stream: TextIO,
    render_brief: BriefRenderer,
    architecture_context: ArchitectureContext,
    adapter_for: AdapterFor = configured_adapter,
    client_for: Callable[[Path], ReviewCommentClient] = github_client,
    clock: Clock = time.time,
    sleep: Sleep = time.sleep,
    flags: RunnerFlags = NO_FLAGS,
    only: Collection[int] = (),
    skip: Collection[int] = (),
    refresh_settings: bool = False,
) -> Delivered:
    with job.driver_lock(repo, phase):
        run = prepare_run(
            workspace,
            repo,
            phase,
            stream=stream,
            render_brief=render_brief,
            architecture_context=architecture_context,
            adapter_for=adapter_for,
            clock=clock,
            sleep=sleep,
            flags=flags,
            refresh_settings=refresh_settings,
        )
        opened = False
        try:
            run.progress.open_run(
                RunFlags(prefer=flags.prefer, exclude=flags.exclude, runner=flags.runner)
            )
            opened = True
            client = client_for(run.ready.place.worktree)
            response = prepare_response(run, client, only=only, skip=skip)
            delivered = publish_response(run, workspace, client, response)
            if delivered.draft:
                run.progress.finish_run("blocked", delivered.blocker)
            else:
                run.progress.finish_run("done")
            return delivered
        except Exception as error:
            reason = f"{type(error).__name__}: {error}"
            run.progress.detail("the response stopped", reason)
            if opened:
                run.progress.finish_run("failed", reason)
            raise
