"""Handler for `orchestra land`."""

from __future__ import annotations

import argparse
from pathlib import Path

from orchestra.conductor.cli.options import store_path, work_dir
from orchestra.tools.command_kit import Command, CommandError, emit_json, fail

GATE_FAILED_EXIT = 5


def _configure(parser: argparse.ArgumentParser) -> None:
    parser.description = (
        "Run the phase gate and publish a Ready PR, or pass --draft to publish a Draft PR "
        "with blockers and Contract Deviations when the repair circuit breaker trips."
    )
    parser.add_argument("--phase", required=True, help="Phase slug")
    parser.add_argument("--cwd", default=None, help="Phase worktree (default: process cwd)")
    parser.add_argument("--base", help="Pull request base branch (default: Landing base)")
    parser.add_argument("--remote", default="origin", help="Git remote to publish")
    parser.add_argument(
        "--poll-interval", type=float, default=10, help="CI polling interval in seconds"
    )
    parser.add_argument("--timeout", type=float, default=1800, help="Maximum CI wait in seconds")
    parser.add_argument(
        "--draft",
        action="store_true",
        help="Publish a Draft PR with blockers and recommended options when the circuit breaker trips",
    )
    parser.add_argument(
        "--blocker-summary",
        default="",
        help="Blocker summary text to include in a Draft PR",
    )
    parser.add_argument(
        "--blocker-file",
        default=None,
        help="Path to a markdown/text blocker summary file for a Draft PR",
    )
    parser.add_argument(
        "--contract-deviation",
        action="append",
        default=[],
        help="Explicit Contract Deviation note to surface on the PR (repeatable)",
    )
    parser.add_argument(
        "--store",
        default=None,
        metavar="DIR",
        help=(
            "Store repo root (default: $ORCHESTRA_STORE, then resolve from --cwd). "
            "An explicit --store or $ORCHESTRA_STORE beats $CANON_STORE"
        ),
    )


def _read_blocker_summary(args: argparse.Namespace) -> str:
    parts: list[str] = []
    if isinstance(args.blocker_summary, str) and args.blocker_summary.strip():
        parts.append(args.blocker_summary.strip())
    if isinstance(args.blocker_file, str) and args.blocker_file:
        try:
            text = Path(args.blocker_file).expanduser().read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError) as exc:
            raise CommandError(f"cannot read blocker file {args.blocker_file}: {exc}") from exc
        if text:
            parts.append(text)
    return "\n\n".join(parts)


def _handle(args: argparse.Namespace) -> int:
    from orchestra.canon.errors import StoreError
    from orchestra.canon.project import StoreBindingError
    from orchestra.canon.workspace import Access, resolve_for_command
    from orchestra.conductor.landing import land
    from orchestra.conductor.landing.github_pr import GitHubPRError, github_client
    from orchestra.conductor.landing.landing import landing_base

    if not args.draft and (
        (isinstance(args.blocker_summary, str) and args.blocker_summary.strip())
        or (isinstance(args.blocker_file, str) and args.blocker_file)
    ):
        raise CommandError("--blocker-summary and --blocker-file require --draft")
    work = work_dir(args).resolve()
    blocker_summary = _read_blocker_summary(args)
    try:
        client = github_client(work, args.remote)
        workspace = resolve_for_command(work, Access.WRITE, store=store_path(args))
        base: str | None = args.base
        if base is None:
            base = landing_base(workspace.open(), args.phase)
        result = land.land_phase(
            workspace,
            args.phase,
            work,
            client,
            base=base,
            remote=args.remote,
            poll_interval_s=args.poll_interval,
            timeout_s=args.timeout,
            draft=bool(args.draft),
            blocker_summary=blocker_summary,
            contract_deviations=list(args.contract_deviation or []),
        )
    except land.LandGateError as exc:
        for line in exc.lines:
            fail(args, f"{args.phase}: {line}")
        return GATE_FAILED_EXIT
    except (
        GitHubPRError,
        LookupError,
        OSError,
        RuntimeError,
        StoreBindingError,
        StoreError,
        TimeoutError,
        ValueError,
    ) as exc:
        raise CommandError(str(exc)) from exc
    emit_json(
        {
            "ok": result.succeeded or (result.draft and result.result == "blocked"),
            "op": "land",
            "draft": result.draft,
            "pull_request": {
                "number": result.number,
                "url": result.url,
                "head_sha": result.head_sha,
            },
            "checks": [
                {"name": check.name, "status": check.status, "conclusion": check.conclusion}
                for check in result.checks
            ],
            "statuses": result.statuses,
            "result": result.result,
        }
    )
    return result.exit_code


def commands() -> list[Command]:
    return [
        Command(
            "land",
            "Run the phase gate and publish the pull request",
            configure=_configure,
            handle=_handle,
        )
    ]
