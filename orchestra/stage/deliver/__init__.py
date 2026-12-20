"""Run the deliver workflow as code; agent jobs do the leaf work."""

from __future__ import annotations

import time
from collections.abc import Callable, Collection
from contextlib import nullcontext
from pathlib import Path
from typing import TextIO

from orchestra.canon.job import refuse_job_write
from orchestra.canon.project_config import load_project_config
from orchestra.canon.workspace import Workspace
from orchestra.conductor.agents.ledger import Clock, Ledger, ledger_path
from orchestra.conductor.agents.telemetry import RunFlags
from orchestra.conductor.cli.wave_commands import BriefRenderer
from orchestra.conductor.landing.github_pr import github_client
from orchestra.conductor.landing.landing import latest_landing
from orchestra.conductor.landing.review_comments import ReviewCommentClient
from orchestra.conductor.verification.evidence.revision import revision_matches
from orchestra.conductor.verification.review.repair_brief import ArchitectureContext
from orchestra.stage.deliver import job, preflight
from orchestra.stage.deliver.build_loop import build
from orchestra.stage.deliver.context import Run
from orchestra.stage.deliver.finish import ClientFor, Delivered, finish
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
) -> Run:
    """Run deliver preflight and construct the context used by its drivers."""
    project = workspace.open()
    refuse_job_write(project.store_path)
    ready = preflight.prepare(project, repo, phase, flags)
    settings = load_project_config(ready.place.worktree).deliver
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
    )


def deliver(
    workspace: Workspace,
    repo: Path,
    phase: str,
    *,
    stream: TextIO,
    render_brief: BriefRenderer,
    architecture_context: ArchitectureContext,
    adapter_for: AdapterFor = configured_adapter,
    client_for: ClientFor = github_client,
    clock: Clock = time.time,
    sleep: Sleep = time.sleep,
    flags: RunnerFlags = NO_FLAGS,
    acquire_lock: bool = True,
) -> Delivered:
    """Start at the first unfinished step that the store and git show."""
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
    )
    lock_ctx = job.driver_lock(run.ready.place.repo, run.phase) if acquire_lock else nullcontext()
    with lock_ctx:
        try:
            run.progress.open_run(
                RunFlags(prefer=flags.prefer, exclude=flags.exclude, runner=flags.runner)
            )
            if done := _landed(run):
                run.progress.update_run(stage="finish")
                run.progress.finish_run("done")
                return done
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
            if delivered.draft:
                run.progress.finish_run("blocked", delivered.blocker)
            else:
                run.progress.finish_run("done")
            return delivered
        except (Exception, KeyboardInterrupt) as error:
            reason = f"{type(error).__name__}: {error}"
            run.progress.detail("the run stopped", reason)
            run.progress.finish_run("failed", reason)
            raise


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
