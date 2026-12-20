"""Handlers for `orchestra wave` and `orchestra task`."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from orchestra.conductor.cli.options import open_project, work_dir
from orchestra.tools.command_kit import Command, CommandError, emit_json, fail

if TYPE_CHECKING:
    from orchestra.canon.project import Project
    from orchestra.canon.types import Record


class BriefRenderer(Protocol):
    def __call__(
        self,
        subject: str,
        records: list[Record],
        *,
        root: Path | None = None,
        project: Project | None = None,
    ) -> str: ...


def _wave_start(args: argparse.Namespace, render_brief: BriefRenderer) -> int:
    from orchestra.canon.errors import RecordShapeError, StoreError
    from orchestra.canon.project import StoreBindingError
    from orchestra.canon.workspace import Access
    from orchestra.conductor.tasks import wave
    from orchestra.score.planning.artifacts import ArtifactError
    from orchestra.tools.git import Git

    start = work_dir(args)
    project = open_project(args, start, Access.WRITE)
    try:
        repo = Git(start).primary_checkout()
        result = wave.start(project, repo, args.phase)
        records = project.records()
        briefs = {
            t.task: render_brief(t.task, records, root=Path(t.write_root), project=project)
            for t in result.tasks
        }
    except (
        wave.WaveError,
        ArtifactError,
        RecordShapeError,
        OSError,
        RuntimeError,
        StoreBindingError,
        StoreError,
        ValueError,
    ) as exc:
        raise CommandError(f"{args.phase}: {exc}") from exc
    if args.json:
        if result.runner is not None:
            emit_json(
                {
                    "phase": result.phase,
                    "wave": result.wave,
                    "execution_mode": result.execution_mode,
                    "task": result.runner.task,
                    "state": result.runner.state,
                    "execution_report": result.runner.report_id,
                    "checks": list(result.runner.checks),
                    "refusal_reasons": list(result.runner.refusal_reasons),
                }
            )
            return result.exit_code
        emit_json(
            {
                "phase": result.phase,
                "wave": result.wave,
                "execution_mode": result.execution_mode,
                "tasks": [
                    {
                        "task": t.task,
                        "executor": t.executor,
                        "write_root": t.write_root,
                        "branch": t.branch,
                        "brief": briefs[t.task],
                    }
                    for t in result.tasks
                ],
            }
        )
        return 0
    if result.runner is not None:
        print(f"## {result.runner.task} ({result.runner.state})")
        for check in result.runner.checks:
            print(f"{check['subject']}: exit {check['exit_code']} {check['message']}")
        for reason in result.runner.refusal_reasons:
            print(reason)
        return result.exit_code
    for t in result.tasks:
        print(f"## {t.task} ({t.executor}) {t.write_root}\n")
        print(briefs[t.task])
    return 0


def _wave_end(args: argparse.Namespace) -> int:
    from orchestra.canon.errors import StoreError
    from orchestra.canon.project import StoreBindingError
    from orchestra.canon.workspace import Access
    from orchestra.conductor.landing.landing import LandingPlaceError
    from orchestra.conductor.tasks import wave
    from orchestra.tools.git import Git

    start = work_dir(args)
    project = open_project(args, start, Access.WRITE)
    try:
        result = wave.end(project, Git(start).primary_checkout(), args.phase)
    except (
        wave.WaveError,
        LandingPlaceError,
        OSError,
        RuntimeError,
        StoreBindingError,
        StoreError,
    ) as exc:
        raise CommandError(f"{args.phase}: {exc}") from exc
    if args.json:
        emit_json(
            {
                "phase": result.phase,
                "merged": list(result.merged),
                "skipped": [{"task": t, "reason": why} for t, why in result.skipped],
                "conflict": result.conflict,
            }
        )
    else:
        for task_slug in result.merged:
            print(f"merged task/{result.phase}/{task_slug}")
        for task_slug, why in result.skipped:
            print(f"skipped {task_slug}: {why}")
        if result.conflict:
            print(f"conflict merging {result.conflict}")
    return result.exit_code


def _wave_resolve(args: argparse.Namespace) -> int:
    from orchestra.canon.errors import StoreError
    from orchestra.canon.project import StoreBindingError
    from orchestra.canon.workspace import Access
    from orchestra.conductor.landing.landing import LandingPlaceError
    from orchestra.conductor.tasks import wave
    from orchestra.tools.git import Git

    start = work_dir(args)
    project = open_project(args, start, Access.WRITE)
    try:
        result = wave.resolve(project, Git(start).primary_checkout(), args.phase, args.task)
    except (
        wave.WaveError,
        LandingPlaceError,
        OSError,
        RuntimeError,
        StoreBindingError,
        StoreError,
    ) as exc:
        raise CommandError(f"{args.phase}: {exc}") from exc
    if args.json:
        emit_json(
            {
                "phase": result.phase,
                "task": result.task,
                "ready": result.ready,
                "refusals": list(result.refusals),
                "commit": result.commit,
            }
        )
    elif result.ready:
        print(f"resolved {result.task}: merge commit {result.commit}")
    for reason in result.refusals:
        fail(args, f"{args.phase}: {reason}")
    return result.exit_code


def _task_land(args: argparse.Namespace) -> int:
    from orchestra.canon.errors import StoreError
    from orchestra.canon.project import StoreBindingError
    from orchestra.canon.workspace import Access
    from orchestra.conductor.tasks import land_task, wave
    from orchestra.conductor.tasks.task_landing import land_and_close
    from orchestra.conductor.verification.evidence.evidence import EVIDENCE_SCHEMA, EvidenceError
    from orchestra.tools.git import Git

    if args.schema:
        emit_json(EVIDENCE_SCHEMA)
        return 0
    if not args.task or not args.evidence:
        raise CommandError("a task and --evidence are required")
    start = work_dir(args)
    project = open_project(args, start, Access.WRITE)
    try:
        repo = Git(start).primary_checkout()
        landing = land_and_close(project, repo, args.task, Path(args.evidence))
    except (
        EvidenceError,
        land_task.LandError,
        wave.WaveError,
        OSError,
        RuntimeError,
        StoreBindingError,
        StoreError,
    ) as exc:
        raise CommandError(f"{args.task}: {exc}") from exc
    landed, closure = landing.landed, landing.closure
    if args.json:
        emit_json(
            {
                "task": landed.task,
                "commit": landed.commit,
                "revision": landed.revision,
                "execution_report": landed.report_id,
                "check_runs": [c.check_run_id for c in landed.checks],
                "state": closure.state,
                "reasons": list(closure.reasons),
                "question": closure.question_id,
            }
        )
    else:
        print(
            f"{landed.task}: {closure.state} (report {landed.report_id}, "
            f"revision {landed.revision})"
        )
        for reason in closure.reasons:
            print(f"  {reason}", file=sys.stderr)
    return closure.code


def _task_resume(args: argparse.Namespace) -> int:
    from orchestra.canon.errors import StoreError
    from orchestra.canon.project import StoreBindingError
    from orchestra.canon.workspace import Access
    from orchestra.conductor.landing.landing import LandingPlaceError
    from orchestra.conductor.tasks.resume import task_resume

    start = work_dir(args)
    project = open_project(args, start, Access.READ)
    try:
        report = task_resume.resume(project, args.task)
    except (
        task_resume.ResumeError,
        LandingPlaceError,
        OSError,
        RuntimeError,
        StoreBindingError,
        StoreError,
    ) as exc:
        raise CommandError(f"{args.task}: {exc}") from exc
    if args.json:
        emit_json(
            {
                "task": report.task,
                "worktree": report.worktree,
                "step": report.step,
                "commits_ahead": report.commits_ahead,
                "dirty": report.dirty,
                "pending_acceptances": list(report.pending_acceptances),
            }
        )
    else:
        print(f"resume {report.task} at step {report.step}")
        for acceptance in report.pending_acceptances:
            print(f"  run check for {acceptance}")
    return 0


def _configure_wave_start(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("phase", help="Phase slug")
    parser.add_argument("--json", action="store_true", help="Print one JSON object")
    parser.add_argument("--cwd", default=None, help="Directory inside the repo (default: cwd)")
    parser.add_argument("--store", default=None, metavar="DIR", help="Store repo root")


def _configure_wave_resolve(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("phase", help="Phase slug")
    parser.add_argument("task", help="Task slug whose merge conflicted")
    parser.add_argument("--json", action="store_true", help="Print one JSON object")
    parser.add_argument("--cwd", default=None, help="Directory inside the repo (default: cwd)")
    parser.add_argument("--store", default=None, metavar="DIR", help="Store repo root")


def _configure_task_resume(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("task", help="Work-item subject")
    parser.add_argument("--json", action="store_true", help="Print one JSON object")
    parser.add_argument("--cwd", default=None, help="Directory inside the repo (default: cwd)")
    parser.add_argument("--store", default=None, metavar="DIR", help="Store repo root")


def _configure_task_land(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("task", nargs="?", help="Work-item subject")
    parser.add_argument("--evidence", default=None, help="Evidence JSON file")
    parser.add_argument("--schema", action="store_true", help="Print the evidence JSON schema")
    parser.add_argument("--json", action="store_true", help="Print one JSON object")
    parser.add_argument("--cwd", default=None, help="Directory inside the repo (default: cwd)")
    parser.add_argument("--store", default=None, metavar="DIR", help="Store repo root")


def commands(render_brief: BriefRenderer) -> list[Command]:
    return [
        Command(
            "wave",
            "Start and end the waves of a phase",
            plumbing=True,
            children=(
                Command(
                    "start",
                    "Cut task branches and worktrees for the next ready wave and mark it "
                    "in progress",
                    configure=_configure_wave_start,
                    handle=lambda args: _wave_start(args, render_brief),
                ),
                Command(
                    "end",
                    "Merge each passing task branch into the phase branch in task-slug order",
                    configure=_configure_wave_start,
                    handle=_wave_end,
                ),
                Command(
                    "resolve",
                    "Finish a conflicted task merge once both tasks' work is kept",
                    configure=_configure_wave_resolve,
                    handle=_wave_resolve,
                ),
            ),
        ),
        Command(
            "task",
            "Manage one task",
            children=(
                Command(
                    "resume",
                    "Name the first unfinished step of an in-progress task with no live executor",
                    configure=_configure_task_resume,
                    handle=_task_resume,
                ),
                Command(
                    "land",
                    "Commit a task worktree, record its evidence, run its checks, close it",
                    plumbing=True,
                    configure=_configure_task_land,
                    handle=_task_land,
                ),
            ),
        ),
    ]
