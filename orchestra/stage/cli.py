from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping, Sequence
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, TypeGuard

from orchestra.tools.command_kit import Command, CommandError, emit_json

if TYPE_CHECKING:
    from orchestra.canon.project import Project
    from orchestra.canon.store_commands import Recoverer, RecoveryOutcome, Scanner, StoreFinding
    from orchestra.canon.types import Record


def _configure_install(install: argparse.ArgumentParser) -> None:
    install.add_argument(
        "--only",
        action="append",
        metavar="HOST",
        default=[],
        help=("Install only this provider id; repeat for more (default: detected hosts)"),
    )
    install.add_argument(
        "--all",
        action="store_true",
        help="Select every provider in the matrix",
    )
    scope = install.add_mutually_exclusive_group()
    scope.add_argument(
        "--scope",
        choices=("project", "global"),
        default=None,
        help="Install into the project or the user directories",
    )
    scope.add_argument(
        "--global",
        dest="scope",
        action="store_const",
        const="global",
        help="Alias for --scope global",
    )
    install.add_argument(
        "--list",
        "-l",
        dest="list_only",
        action="store_true",
        help="Print the provider matrix with project/global detection",
    )
    install.add_argument(
        "--copy",
        action="store_true",
        help="Copy payload instead of symlinking to this checkout",
    )
    install.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the plan and write nothing",
    )
    install.add_argument(
        "--uninstall",
        action="store_true",
        help="Remove exactly what the adapter registered",
    )
    interactive = install.add_mutually_exclusive_group()
    interactive.add_argument(
        "--interactive",
        action="store_true",
        help="Force the host wizard even when standard input is not a TTY",
    )
    interactive.add_argument(
        "--non-interactive",
        "--yes",
        "-y",
        dest="non_interactive",
        action="store_true",
        help="Never prompt; use --only/--all or detected hosts",
    )
    install.add_argument(
        "--home",
        default=None,
        metavar="DIR",
        help="Redirect the whole install under DIR (tests, throwaway homes)",
    )


def store_operations() -> tuple[Scanner, Recoverer]:
    return _scan_store, _recover_store


def _scan_store(records: Sequence[Record]) -> list[StoreFinding]:
    from orchestra.stage.store_tools import scan

    return scan(records)


def _recover_store(project: Project, apply: bool) -> RecoveryOutcome:
    from orchestra.stage.store_tools import recover

    return recover(project, apply)


def _configure_hook(hook: argparse.ArgumentParser) -> None:
    mode = hook.add_mutually_exclusive_group()
    mode.add_argument("--claude", action="store_true", help="Claude Code output")
    mode.add_argument("--cursor", action="store_true", help="Plain output (default)")


def _configure_hook_edit(hook: argparse.ArgumentParser) -> None:
    mode = hook.add_mutually_exclusive_group(required=True)
    for flag, host in (
        ("--claude", "Claude Code"),
        ("--cursor", "Cursor"),
        ("--opencode", "OpenCode"),
    ):
        mode.add_argument(
            flag, dest="host", action="store_const", const=flag, help=f"{host} input and output"
        )


def _install(args: argparse.Namespace) -> int:
    from orchestra.stage.install import main as install_main

    return install_main(args)


def _hook(name: str, args: argparse.Namespace) -> int:
    from orchestra.stage import hooks

    return hooks.run(name, hooks.CLAUDE if args.claude else hooks.CURSOR)


def serve_hook_stop(argv: Sequence[str]) -> int | None:
    """Answer a plain `hook-stop` call from the resident server, before the parser loads."""
    if list(argv[:1]) != ["hook-stop"]:
        return None
    from orchestra.stage import hook_client

    return hook_client.run(list(argv))


def _hook_start(args: argparse.Namespace) -> int:
    code = _hook("hook-start", args)
    from orchestra.canon.job import inside_job
    from orchestra.stage import hook_client

    if hook_client.enabled() and not inside_job():
        try:
            hook_client.ensure_server()
        except hook_client.HookServerError as error:
            print(f"hook-start: stop hooks will report this: {error}", file=sys.stderr)
    return code


def _hook_stop(args: argparse.Namespace) -> int:
    return _hook("hook-stop", args)


def _hook_edit(args: argparse.Namespace) -> int:
    from orchestra.stage import hooks

    return hooks.run_edit_hook(args.host)


def _configure_ingest(parser: argparse.ArgumentParser) -> None:
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--bundle", help="Signed result bundle to ingest")
    source.add_argument("--commit", help="Full commit sha whose CI bundles to fetch and ingest")
    parser.add_argument("--cwd", default=None, help="Repository root (default: process cwd)")
    parser.add_argument("--store", default=None, metavar="DIR", help="Store repo root")


def _ingest(args: argparse.Namespace) -> int:
    from orchestra.canon.errors import StoreError
    from orchestra.canon.workspace import Access, open_for_command
    from orchestra.stage.after_merge import AfterMergeError
    from orchestra.stage.ingest import Commit, FetchError, ingest_results
    from orchestra.tuner.evidence.bundle import BundleError

    root = Path(args.cwd).expanduser() if args.cwd else Path.cwd()
    store = Path(args.store).expanduser() if args.store else None
    project = open_for_command(root, Access.WRITE, store=store)
    source = Commit(args.commit) if args.bundle is None else Path(args.bundle).expanduser()
    try:
        ingested = ingest_results(project, root, source)
    except FetchError as error:
        raise CommandError(f"fetch failed: {error}", 1) from error
    except BundleError as error:
        raise CommandError(f"bundle refused: {error}", 1) from error
    except AfterMergeError as error:
        raise CommandError(f"check-runs written, findings incomplete: {error}", 1) from error
    except StoreError as error:
        raise CommandError(f"store error: {error}") from error
    output = {
        "written": [record["id"] for record in ingested.written],
        "findings": [record["id"] for record in ingested.findings],
    }
    if ingested.repairs:
        output["repairs"] = [repair.line() for repair in ingested.repairs]
    emit_json(output)
    return 0


def _configure_tune(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--cwd", default=None, help="Repository root (default: process cwd)")
    parser.add_argument("--store", default=None, metavar="DIR", help="Store repo root")


def _tune(args: argparse.Namespace) -> int:
    from orchestra.canon.errors import StoreError
    from orchestra.canon.workspace import Access, open_for_command
    from orchestra.config.project_config import ProjectConfigError, load_project_config
    from orchestra.stage.level_tune import proposals, write_ideas

    root = Path(args.cwd).expanduser() if args.cwd else Path.cwd()
    store = Path(args.store).expanduser() if args.store else None
    project = open_for_command(root, Access.WRITE, store=store)
    try:
        config = load_project_config(root)
        found = proposals(project.records(), config)
        entries = write_ideas(project, found)
    except ProjectConfigError as error:
        raise CommandError(f"cannot read the check catalog: {error}") from error
    except StoreError as error:
        raise CommandError(f"store error: {error}") from error
    emit_json({"ok": True, "proposals": entries})
    return 0


def _configure_deliver_run(
    parser: argparse.ArgumentParser,
    *,
    phase_help: str = "Phase slug with an active blueprint",
    positional: str | None = "phase",
) -> None:
    if positional is not None:
        parser.add_argument(positional, help=phase_help)
    parser.add_argument("--cwd", default=None, help="Directory inside the repo (default: cwd)")
    parser.add_argument(
        "--prefer",
        action="append",
        default=[],
        metavar="RUNNER",
        help="Pick this runner first when it can take the job; repeat for more",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="RUNNER",
        help="Never pick this runner; repeat for more",
    )
    parser.add_argument("--runner", metavar="RUNNER", help="Run every job on this runner")


def _configure_deliver_phase(
    parser: argparse.ArgumentParser,
    *,
    phase_help: str = "Phase slug with an active blueprint",
    positional: str | None = "phase",
) -> None:
    _configure_deliver_run(parser, phase_help=phase_help, positional=positional)
    parser.add_argument(
        "--refresh-settings",
        action="store_true",
        help="Resolve the operational settings again and replace the saved file",
    )


def _configure_deliver_milestone(parser: argparse.ArgumentParser) -> None:
    _configure_deliver_run(parser, phase_help="Milestone slug", positional="slug")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--poll", action="store_true", help="Report the latest run")
    modes.add_argument("--cancel", action="store_true", help="Stop the latest worker")
    modes.add_argument("--foreground", action="store_true", help="Run in this process")
    parser.add_argument("--parallel", type=int, default=None, help="Maximum concurrent phases")
    parser.add_argument(
        "--wait", type=float, metavar="SECONDS", help="Wait for the worker when polling"
    )


def _deliver_milestone(args: argparse.Namespace) -> int:
    from orchestra.canon.errors import StoreError
    from orchestra.canon.workspace import Access, resolve_for_command
    from orchestra.stage.deliver import milestone, milestone_job
    from orchestra.stage.deliver.routing import RunnerFlags
    from orchestra.tools.errors import ToolError
    from orchestra.tools.git import Git
    from orchestra.views.cli import architecture_context, render_brief

    if args.wait is not None and not args.poll:
        raise CommandError("--wait requires --poll")
    if args.parallel is not None and (args.poll or args.cancel):
        raise CommandError("--parallel cannot be used with --poll or --cancel")
    if (args.poll or args.cancel) and (args.runner or args.prefer or args.exclude):
        raise CommandError("runner flags require a start")
    if args.runner and (args.prefer or args.exclude):
        raise CommandError("--runner cannot be used with --prefer or --exclude")
    if args.parallel is not None:
        from orchestra.stage.deliver.milestone_schedule import parallel_limit

        try:
            parallel_limit(args.parallel)
        except ValueError as error:
            raise CommandError(f"{args.slug}: {error}") from error
    start = Path(args.cwd).expanduser() if args.cwd else Path.cwd()
    try:
        repo = Git(start).primary_checkout()
        if args.poll or args.cancel:
            response = (
                milestone_job.poll(
                    repo, args.slug, wait_s=args.wait if args.wait is not None else 0
                )
                if args.poll
                else milestone_job.cancel(repo, args.slug)
            )
        else:
            workspace = resolve_for_command(start, Access.WRITE)
            flags = RunnerFlags(tuple(args.prefer), tuple(args.exclude), args.runner)
            parallel = args.parallel
            if parallel is None:
                from orchestra.config.resolve import resolve_worktree

                parallel = resolve_worktree(Git(start).root(), repo).queue_parallel
            if args.foreground:
                milestone.validate_start(workspace, args.slug)
                _, response = milestone_job.run_foreground(
                    repo,
                    args.slug,
                    lambda: milestone.run(
                        workspace,
                        repo,
                        args.slug,
                        cwd=start,
                        stream=sys.stderr,
                        render_brief=render_brief,
                        architecture_context=architecture_context,
                        flags=flags,
                        parallel=parallel,
                    ),
                )
            else:
                worker = milestone_job.start(
                    workspace, start, repo, args.slug, flags=flags, parallel=parallel
                )
                response = {
                    "state": "started",
                    "run_id": worker.run_id,
                    "pid": worker.pid,
                    "log": str(worker.log_path),
                    "worker_log": str(worker.worker_log),
                    "exit_code": 0,
                }
    except (LookupError, OSError, RuntimeError, StoreError, ToolError, ValueError) as error:
        raise CommandError(f"{args.slug}: {error}") from error
    code = response.get("exit_code")
    if not isinstance(code, int):
        raise CommandError(f"{args.slug}: milestone result has no integer exit code")
    emit_json(response)
    return code


def _configure_queue(parser: argparse.ArgumentParser, *, operation: str) -> None:
    if operation == "start":
        _configure_deliver_run(parser, positional=None)
        parser.add_argument("--until", required=True, help="Stop time with offset, or local HH:MM")
        parser.add_argument("--parallel", type=int, default=None, help="Maximum active phases")
        return
    parser.add_argument("--cwd", help="Directory inside the repo (default: cwd)")
    if operation in ("add", "remove"):
        parser.add_argument(
            "--phase", action="store_true", help="The slug names a standalone phase"
        )
    if operation == "add":
        parser.add_argument("slug", help="Milestone or standalone phase slug")
        parser.add_argument("--position", type=int, help="Insert at this one-based position")
    elif operation == "remove":
        parser.add_argument("slug", nargs="?", help="Milestone or standalone phase slug")
        parser.add_argument("--finished", action="store_true", help="Remove all finished items")
    elif operation == "poll":
        parser.add_argument(
            "--wait",
            type=float,
            nargs="?",
            const=60.0,
            metavar="SECONDS",
            help="Wait up to this many seconds (default with flag: 60)",
        )


def _deliver_queue(args: argparse.Namespace, *, operation: str) -> int:
    from orchestra.canon.errors import StoreError
    from orchestra.canon.types import JsonObject
    from orchestra.canon.workspace import Access, resolve_for_command
    from orchestra.config.project_config import ProjectConfigError
    from orchestra.stage.deliver import queue_job, queue_store
    from orchestra.stage.deliver.routing import RunnerFlags
    from orchestra.tools.errors import ToolError
    from orchestra.tools.git import Git

    cwd = Path(args.cwd).expanduser() if args.cwd else Path.cwd()
    output: JsonObject
    try:
        repo = Git(cwd).primary_checkout()
        if operation == "add":
            workspace = resolve_for_command(cwd, Access.READ)
            item = queue_store.add(
                workspace, repo, args.slug, phase=args.phase, position=args.position
            )
            output = {"item": item}
        elif operation == "remove":
            output = {
                "removed": queue_store.remove(
                    repo, args.slug, phase=args.phase, finished=args.finished
                )
            }
        elif operation == "list":
            output = {"items": list(queue_store.items(queue_store.directory(repo)))}
        elif operation == "start":
            workspace = resolve_for_command(cwd, Access.READ)
            flags = RunnerFlags(tuple(args.prefer), tuple(args.exclude), args.runner)
            parallel = args.parallel
            if parallel is None:
                from orchestra.config.resolve import resolve_worktree

                parallel = resolve_worktree(Git(cwd).root(), repo).queue_parallel
            worker = queue_job.start(
                workspace, cwd, repo, args.until, flags=flags, parallel=parallel
            )
            output = {"state": "started", "run_id": worker.run_id, "pid": worker.pid}
        elif operation == "poll":
            output = queue_job.poll(repo, wait_s=args.wait if args.wait is not None else 0.0)
        else:
            output = queue_job.cancel(repo)
    except (
        LookupError,
        OSError,
        ProjectConfigError,
        RuntimeError,
        StoreError,
        ToolError,
        ValueError,
    ) as error:
        raise CommandError(str(error)) from error
    code = output.get("exit_code", 0)
    if type(code) is not int:
        raise CommandError("queue result has no integer exit code")
    emit_json(output)
    return code


def _configure_deliver_poll(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("phase", help="Phase slug")
    parser.add_argument("--cwd", default=None, help="Directory inside the repo (default: cwd)")
    parser.add_argument(
        "--run-id", default=None, help="Detached deliver run id (default: latest run)"
    )
    parser.add_argument(
        "--wait",
        type=float,
        default=0.0,
        help="Wait up to this many seconds for the run to finish (default: 0)",
    )


def _configure_deliver_cancel(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("phase", help="Phase slug")
    parser.add_argument("--cwd", default=None, help="Directory inside the repo (default: cwd)")
    parser.add_argument(
        "--run-id", default=None, help="Detached deliver run id (default: latest run)"
    )


def _configure_deliver_resolve(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("phase", help="Phase slug with an active blueprint")
    parser.add_argument("--cwd", default=None, help="Directory inside the repo (default: cwd)")


def _configure_deliver_respond(parser: argparse.ArgumentParser) -> None:
    _configure_deliver_phase(parser)
    parser.add_argument(
        "--only",
        type=int,
        action="append",
        default=[],
        metavar="COMMENT-ID",
        help="Select only these reviewer comments; repeat for more",
    )
    parser.add_argument(
        "--skip",
        type=int,
        action="append",
        default=[],
        metavar="COMMENT-ID",
        help="Skip this comment when selecting new work; repeat for more",
    )


def _deliver_command(args: argparse.Namespace, *, respond: bool) -> int:
    from orchestra.canon.errors import StoreError
    from orchestra.canon.project import StoreBindingError
    from orchestra.canon.workspace import Access, resolve_for_command
    from orchestra.score.planning.artifacts import ArtifactError
    from orchestra.stage import deliver
    from orchestra.stage.deliver.routing import RunnerFlags
    from orchestra.tools.git import Git
    from orchestra.views.cli import architecture_context, render_brief

    start = Path(args.cwd).expanduser() if args.cwd else Path.cwd()
    workspace = resolve_for_command(start, Access.WRITE)
    try:
        repo = Git(start).primary_checkout()
        flags = RunnerFlags(tuple(args.prefer), tuple(args.exclude), args.runner)
        refresh_settings = bool(getattr(args, "refresh_settings", False))
        if respond:
            delivered = deliver.respond_to_reviews(
                workspace,
                repo,
                args.phase,
                stream=sys.stderr,
                render_brief=render_brief,
                architecture_context=architecture_context,
                flags=flags,
                only=args.only,
                skip=args.skip,
                refresh_settings=refresh_settings,
            )
        else:
            delivered = deliver.deliver(
                workspace,
                repo,
                args.phase,
                cwd=Path.cwd(),
                stream=sys.stderr,
                render_brief=render_brief,
                architecture_context=architecture_context,
                flags=flags,
                refresh_settings=refresh_settings,
            )
    except (
        ArtifactError,
        LookupError,
        OSError,
        RuntimeError,
        StoreBindingError,
        StoreError,
        ValueError,
    ) as exc:
        raise CommandError(f"{args.phase}: {exc}") from exc
    emit_json(
        {
            "ok": not delivered.blocked,
            "op": "deliver-respond" if respond else "deliver-run",
            "phase": args.phase,
            "result": delivered.result,
            "url": delivered.url,
            "blocker": delivered.blocker,
        }
    )
    return 1 if delivered.blocked else 0


def _deliver_run(args: argparse.Namespace) -> int:
    return _deliver_command(args, respond=False)


def _configure_deliver_merge(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("phase")
    parser.add_argument("--cwd")
    parser.add_argument("--head", required=True, help="Full SHA of the open pull request head")
    parser.add_argument("--cancel", action="store_true", help="Remove the pending merge request")


def _deliver_merge(args: argparse.Namespace) -> int:
    from orchestra.canon.errors import StoreError
    from orchestra.canon.project import StoreBindingError
    from orchestra.canon.workspace import Access, resolve_for_command
    from orchestra.score.planning.artifacts import ArtifactError
    from orchestra.stage.deliver import job
    from orchestra.tools.git import Git

    start = Path(args.cwd).expanduser() if args.cwd else Path.cwd()
    workspace = resolve_for_command(start, Access.WRITE)
    try:
        repo = Git(start).primary_checkout()
        job.change_merge_request(workspace.open(), repo, args.phase, args.head, cancel=args.cancel)
        worker = None if args.cancel else job.start_for_merge(workspace, start, repo, args.phase)
    except (
        ArtifactError,
        LookupError,
        OSError,
        RuntimeError,
        StoreBindingError,
        StoreError,
        ValueError,
    ) as error:
        raise CommandError(f"{args.phase}: {error}") from error
    emit_json(
        {
            "ok": True,
            "op": "deliver-merge",
            "phase": args.phase,
            "head": args.head,
            "cancelled": args.cancel,
            "run_id": worker.run_id if worker is not None else None,
        }
    )
    return 0


def _deliver_start(args: argparse.Namespace) -> int:
    from orchestra.canon.errors import StoreError
    from orchestra.canon.project import StoreBindingError
    from orchestra.canon.workspace import Access, resolve_for_command
    from orchestra.score.planning.artifacts import ArtifactError
    from orchestra.stage import deliver
    from orchestra.stage.deliver.routing import RunnerFlags
    from orchestra.tools.errors import ToolError
    from orchestra.tools.git import Git

    start = Path(args.cwd).expanduser() if args.cwd else Path.cwd()
    workspace = resolve_for_command(start, Access.WRITE)
    try:
        repo = Git(start).primary_checkout()
        flags = RunnerFlags(tuple(args.prefer), tuple(args.exclude), args.runner)
        started = deliver.job.start(
            workspace,
            start,
            repo,
            args.phase,
            flags=flags,
            refresh_settings=bool(getattr(args, "refresh_settings", False)),
        )
    except deliver.job.AlreadyMerged as exc:
        raise CommandError(f"{args.phase}: {exc}", 1) from exc
    except (
        ArtifactError,
        LookupError,
        OSError,
        RuntimeError,
        StoreBindingError,
        StoreError,
        ToolError,
        ValueError,
    ) as exc:
        raise CommandError(f"{args.phase}: {exc}") from exc
    emit_json(
        {
            "ok": True,
            "op": "deliver-start",
            "phase": args.phase,
            "run_id": started.run_id,
            "pid": started.pid,
            "log": str(started.log_path),
            "worker_log": str(started.worker_log),
        }
    )
    return 0


def _is_object_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _is_object_dict(value: object) -> TypeGuard[dict[object, object]]:
    return isinstance(value, dict)


def _string_list(value: object, field: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not _is_object_list(value):
        raise CommandError(f"crashed deliver request {field} must be a list of runner names")
    names: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item:
            raise CommandError(f"crashed deliver request {field} must be a list of runner names")
        names.append(item)
    return tuple(names)


def _crashed_request(repo: Path, phase: str, state: Mapping[str, object]) -> dict[str, object]:
    from orchestra.stage.deliver.job import log_directory

    run_id = state.get("run_id")
    if not isinstance(run_id, str) or not run_id:
        raise CommandError(f"{phase}: the crashed deliver run has no run id")
    path = log_directory(repo, phase) / "runs" / run_id / "request.json"
    if not path.is_file():
        raise CommandError(f"{phase}: crashed deliver run {run_id} has no request.json")
    import json

    try:
        parsed: object = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise CommandError(
            f"{phase}: crashed deliver run {run_id} has a malformed request.json"
        ) from error
    if not _is_object_dict(parsed):
        raise CommandError(f"{phase}: crashed deliver run {run_id} request.json is not an object")
    request: dict[str, object] = {}
    for key, item in parsed.items():
        if not isinstance(key, str):
            raise CommandError(f"{phase}: crashed deliver run {run_id} request.json has a bad key")
        request[key] = item
    return request


def _deliver_poll(args: argparse.Namespace) -> int:
    from orchestra.stage import deliver
    from orchestra.tools.errors import ToolError
    from orchestra.tools.git import Git

    start = Path(args.cwd).expanduser() if args.cwd else Path.cwd()
    try:
        repo = Git(start).primary_checkout()
        state = deliver.job.poll(repo, args.phase, run_id=args.run_id, wait_s=args.wait)
        if args.wait > 0 and state.get("reason") == "crashed":
            from orchestra.canon.workspace import Access, resolve_for_command
            from orchestra.stage.deliver.routing import RunnerFlags

            request = _crashed_request(repo, args.phase, state)
            workspace = resolve_for_command(start, Access.WRITE)
            runner_value = request.get("runner")
            if runner_value is not None and not isinstance(runner_value, str):
                raise CommandError(f"{args.phase}: crashed deliver request runner must be a string")
            runner = runner_value if isinstance(runner_value, str) else None
            refresh_settings = False
            if request.get("refresh_settings") is True:
                digest = request.get("settings_digest")
                if isinstance(digest, str):
                    from orchestra.stage.deliver.saved_settings import digest_saved

                    refresh_settings = digest == digest_saved(repo, args.phase)
            started = deliver.job.start(
                workspace,
                start,
                repo,
                args.phase,
                flags=RunnerFlags(
                    _string_list(request.get("prefer"), "prefer"),
                    _string_list(request.get("exclude"), "exclude"),
                    runner,
                ),
                refresh_settings=refresh_settings,
            )
            state = deliver.job.poll(repo, args.phase, run_id=started.run_id, wait_s=args.wait)
    except (LookupError, OSError, RuntimeError, ToolError, ValueError) as exc:
        raise CommandError(f"{args.phase}: {exc}") from exc
    emit_json(state)
    if state.get("state") == deliver.job.RUNNING:
        return 3
    exit_code = state.get("exit_code")
    if not isinstance(exit_code, int):
        raise CommandError(f"{args.phase}: the deliver run result has no integer exit_code")
    return exit_code


def _deliver_cancel(args: argparse.Namespace) -> int:
    from orchestra.stage import deliver
    from orchestra.tools.errors import ToolError
    from orchestra.tools.git import Git

    start = Path(args.cwd).expanduser() if args.cwd else Path.cwd()
    try:
        repo = Git(start).primary_checkout()
        state = deliver.job.cancel(repo, args.phase, run_id=args.run_id)
    except (LookupError, OSError, RuntimeError, ToolError, ValueError) as exc:
        raise CommandError(f"{args.phase}: {exc}") from exc
    emit_json(state)
    return 0


def _deliver_resolve(args: argparse.Namespace) -> int:
    from orchestra.canon.errors import StoreError
    from orchestra.canon.project import StoreBindingError
    from orchestra.canon.workspace import Access, resolve_for_command
    from orchestra.stage import deliver
    from orchestra.tools.git import Git

    start = Path(args.cwd).expanduser() if args.cwd else Path.cwd()
    workspace = resolve_for_command(start, Access.WRITE)
    try:
        repo = Git(start).primary_checkout()
        project = workspace.open()
        resolved = deliver.resolve_contradiction(project, repo, args.phase)
    except (
        LookupError,
        OSError,
        RuntimeError,
        StoreBindingError,
        StoreError,
        ValueError,
    ) as exc:
        raise CommandError(f"{args.phase}: {exc}") from exc
    emit_json(
        {
            "ok": True,
            "op": "deliver-resolve",
            "phase": args.phase,
            "records": list(resolved.record_ids),
            "rounds": list(resolved.rounds),
        }
    )
    return 0


def _deliver_respond(args: argparse.Namespace) -> int:
    return _deliver_command(args, respond=True)


def _configure_plan_job(parser: argparse.ArgumentParser, *, phase_help: str) -> None:
    _configure_deliver_run(parser, phase_help=phase_help)
    parser.add_argument("--store", default=None, metavar="DIR", help="Store repo root")


def _plan_review(args: argparse.Namespace) -> int:
    from orchestra.canon.errors import StoreError
    from orchestra.canon.project import StoreBindingError
    from orchestra.canon.workspace import Access, open_for_command
    from orchestra.score.planning.artifacts import ArtifactError
    from orchestra.stage import plan_review
    from orchestra.stage.deliver.routing import RunnerFlags
    from orchestra.tools.errors import ToolError
    from orchestra.tools.git import Git

    start = Path(args.cwd).expanduser() if args.cwd else Path.cwd()
    store = Path(args.store).expanduser() if args.store else None
    project = open_for_command(start, Access.READ, store=store, refused_exit=1)
    try:
        git = Git(start)
        outcome = plan_review.review(
            project,
            git.root(),
            git.primary_checkout(),
            args.phase,
            stream=sys.stderr,
            flags=RunnerFlags(tuple(args.prefer), tuple(args.exclude), args.runner),
        )
    except (
        ArtifactError,
        LookupError,
        OSError,
        plan_review.ReviewFailed,
        plan_review.ReviewRefused,
        RuntimeError,
        StoreBindingError,
        StoreError,
        ToolError,
        ValueError,
    ) as exc:
        raise CommandError(f"{args.phase}: {exc}", 1) from exc
    emit_json(outcome)
    return 0


def _plan_write(args: argparse.Namespace) -> int:
    from orchestra.canon.errors import StoreError
    from orchestra.canon.project import StoreBindingError
    from orchestra.canon.workspace import Access, open_for_command
    from orchestra.score.planning.artifacts import ArtifactError
    from orchestra.stage import plan_review, plan_write
    from orchestra.stage.deliver.routing import RunnerFlags
    from orchestra.tools.errors import ToolError
    from orchestra.tools.git import Git

    start = Path(args.cwd).expanduser() if args.cwd else Path.cwd()
    store = Path(args.store).expanduser() if args.store else None
    project = open_for_command(start, Access.WRITE, store=store, refused_exit=1)
    try:
        git = Git(start)
        outcome = plan_write.run(
            project,
            git.primary_checkout(),
            args.phase,
            stream=sys.stderr,
            flags=RunnerFlags(tuple(args.prefer), tuple(args.exclude), args.runner),
        )
    except (
        ArtifactError,
        LookupError,
        OSError,
        plan_write.PlanRefused,
        plan_review.ReviewRefused,
        RuntimeError,
        StoreBindingError,
        StoreError,
        ToolError,
        ValueError,
    ) as exc:
        raise CommandError(f"{args.phase}: {exc}", 1) from exc
    emit_json(outcome.record())
    return outcome.exit_code


def plan_commands() -> tuple[Command, ...]:
    return (
        Command(
            "review",
            "Run one read-only review job on the blueprint of a phase and print its gaps",
            configure=partial(
                _configure_plan_job, phase_help="Phase slug with an active blueprint"
            ),
            handle=_plan_review,
        ),
        Command(
            "write",
            "Plan a settled phase with read-only jobs and write its blueprint and work items",
            configure=partial(_configure_plan_job, phase_help="Settled phase slug"),
            handle=_plan_write,
        ),
    )


def level_commands() -> tuple[Command, ...]:
    return (
        Command(
            "tune",
            "Propose moving or removing checks as Composer ideas",
            configure=_configure_tune,
            handle=_tune,
        ),
    )


def verify_commands() -> tuple[Command, ...]:
    return (
        Command(
            "ingest",
            "Write check-runs from signed result bundles",
            configure=_configure_ingest,
            handle=_ingest,
        ),
    )


def _resolve_dev_cwd(args: argparse.Namespace) -> None:
    if args.cwd is None:
        args.cwd = str(Path.cwd())


def _dev_handle(args: argparse.Namespace, action: str) -> int:
    from orchestra.conductor.dev import DevError
    from orchestra.stage import dev

    _resolve_dev_cwd(args)
    try:
        if action == "up":
            return dev.run_up(args)
        if action == "status":
            return dev.run_status(args)
        if action == "logs":
            return dev.run_logs(args)
        if action == "reset":
            return dev.run_reset(args)
        if action == "down":
            return dev.run_down(args)
        return dev.run_doctor(args)
    except DevError as error:
        if args.json:
            emit_json({"ok": False, "error": str(error)})
            return 1
        raise CommandError(str(error), 1) from error


def _dev_up(args: argparse.Namespace) -> int:
    return _dev_handle(args, "up")


def _dev_status(args: argparse.Namespace) -> int:
    return _dev_handle(args, "status")


def _dev_logs(args: argparse.Namespace) -> int:
    return _dev_handle(args, "logs")


def _dev_reset(args: argparse.Namespace) -> int:
    return _dev_handle(args, "reset")


def _dev_down(args: argparse.Namespace) -> int:
    return _dev_handle(args, "down")


def _dev_doctor(args: argparse.Namespace) -> int:
    return _dev_handle(args, "doctor")


def commands() -> list[Command]:
    from orchestra.stage import dev

    return [
        Command(
            "dev",
            "Start and supervise worktree development services",
            children=(
                Command(
                    "up",
                    "Start or reuse a healthy worktree environment",
                    configure=dev.configure_common,
                    handle=_dev_up,
                ),
                Command(
                    "status",
                    "Show the worktree environment",
                    configure=dev.configure_common,
                    handle=_dev_status,
                ),
                Command(
                    "logs", "Show service logs", configure=dev.configure_logs, handle=_dev_logs
                ),
                Command(
                    "reset",
                    "Reset disposable data and restart",
                    configure=dev.configure_common,
                    handle=_dev_reset,
                ),
                Command(
                    "down", "Stop owned services", configure=dev.configure_common, handle=_dev_down
                ),
                Command(
                    "doctor",
                    "Check development prerequisites",
                    configure=dev.configure_common,
                    handle=_dev_doctor,
                ),
            ),
        ),
        Command(
            "deliver",
            "Build, verify and land a planned phase",
            children=(
                Command(
                    "milestone",
                    "Run or resume a milestone",
                    configure=_configure_deliver_milestone,
                    handle=_deliver_milestone,
                ),
                Command(
                    "queue",
                    "Run an ordered queue of milestones and standalone phases",
                    children=tuple(
                        Command(
                            operation,
                            help_text,
                            configure=partial(_configure_queue, operation=operation),
                            handle=partial(_deliver_queue, operation=operation),
                        )
                        for operation, help_text in (
                            ("add", "Add an aligned item"),
                            ("remove", "Remove an item or all finished items"),
                            ("list", "List queued items in order"),
                            ("start", "Start a detached queue worker"),
                            ("poll", "Report the latest queue run"),
                            ("cancel", "Cancel the active queue worker"),
                        )
                    ),
                ),
                Command(
                    "run",
                    "Run the waves, checks, review and repairs, then open the pull request",
                    configure=_configure_deliver_phase,
                    handle=_deliver_run,
                ),
                Command(
                    "start",
                    "Start a detached deliver worker for a planned phase",
                    configure=_configure_deliver_phase,
                    handle=_deliver_start,
                ),
                Command(
                    "poll",
                    "Report whether a detached deliver run finished",
                    configure=_configure_deliver_poll,
                    handle=_deliver_poll,
                ),
                Command(
                    "cancel",
                    "Stop a detached deliver run",
                    configure=_configure_deliver_cancel,
                    handle=_deliver_cancel,
                ),
                Command(
                    "resolve",
                    "Clear a contract contradiction after a human fixes its cause",
                    configure=_configure_deliver_resolve,
                    handle=_deliver_resolve,
                ),
                Command(
                    "respond",
                    "Handle external review comments on a phase pull request",
                    configure=_configure_deliver_respond,
                    handle=_deliver_respond,
                ),
                Command(
                    "merge",
                    "Request or cancel a merge of the published head",
                    configure=_configure_deliver_merge,
                    handle=_deliver_merge,
                ),
            ),
        ),
        Command(
            "install",
            "Install orchestra payload for one or more agent hosts",
            configure=_configure_install,
            handle=_install,
        ),
        Command(
            "hook-start",
            "SessionStart hook: inject the handoff",
            configure=_configure_hook,
            handle=_hook_start,
        ),
        Command(
            "hook-stop",
            "Stop hook: block on validation errors new this session",
            configure=_configure_hook,
            handle=_hook_stop,
        ),
        Command(
            "hook-edit",
            "PostToolUse hook: run the edit checks",
            configure=_configure_hook_edit,
            handle=_hook_edit,
        ),
    ]
