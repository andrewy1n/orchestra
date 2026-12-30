"""Handlers for `orchestra repair` (plan, start, end)."""

from __future__ import annotations

import argparse
import json
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

from orchestra.conductor.cli.options import open_project, work_dir
from orchestra.conductor.cli.repair_records import record_commands
from orchestra.conductor.verification.repair_outcomes import REPAIR_OUTCOMES
from orchestra.tools.command_kit import Command, CommandError, emit_json

if TYPE_CHECKING:
    from orchestra.canon.types import JsonValue
    from orchestra.conductor.landing.repair_round import RepairFailure
    from orchestra.conductor.verification.review.repair_brief import ArchitectureContext

_STORE_HELP = (
    "Store repo root (default: $ORCHESTRA_STORE, then resolve from --cwd). "
    "An explicit --store or $ORCHESTRA_STORE beats $CANON_STORE"
)


def _read_failures(path_arg: str | None) -> tuple[RepairFailure, ...] | None:
    from orchestra.conductor.landing.repair_round import parse_failures_json

    if path_arg is None:
        return None
    path = Path(path_arg).expanduser()
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise CommandError(f"cannot read failures file {path_arg}: {exc}") from exc
    try:
        parsed: JsonValue = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise CommandError(f"invalid JSON in failures file {path_arg}: {exc}") from exc
    try:
        return parse_failures_json(parsed)
    except ValueError as exc:
        raise CommandError(str(exc)) from exc


def _configure_plan(parser: argparse.ArgumentParser) -> None:
    from orchestra.conductor.landing.repair_limits import DEFAULT_MAX_REPAIR_ROUNDS

    parser.add_argument("--phase", required=True, help="Phase slug")
    parser.add_argument("--failures-file", default=None, help="JSON file of structured failures")
    parser.add_argument(
        "--max-rounds",
        type=int,
        default=DEFAULT_MAX_REPAIR_ROUNDS,
        help=f"Circuit breaker max repair rounds (default: {DEFAULT_MAX_REPAIR_ROUNDS})",
    )
    parser.add_argument(
        "--contract-contradiction",
        action="store_true",
        help="Signal that fixing the failure contradicts the Locked Contract",
    )
    parser.add_argument("--json", action="store_true", help="Print one JSON object")
    parser.add_argument("--cwd", default=None, help="Directory inside the repo (default: cwd)")
    parser.add_argument("--store", default=None, metavar="DIR", help=_STORE_HELP)


def _configure_start(parser: argparse.ArgumentParser) -> None:
    _configure_plan(parser)


def _configure_end(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--phase", required=True, help="Phase slug")
    parser.add_argument("--round", required=True, type=int, help="Repair round number")
    parser.add_argument("--base-revision", required=True, help="Phase HEAD before this round")
    parser.add_argument(
        "--lane",
        action="append",
        required=True,
        help="Lane name participating in this round (repeatable)",
    )
    parser.add_argument(
        "--fingerprint",
        action="append",
        required=True,
        help="Failure fingerprint targeted by this round (repeatable)",
    )
    parser.add_argument(
        "--addressed",
        action="append",
        default=[],
        help="Failure fingerprint addressed by this round (repeatable)",
    )
    parser.add_argument(
        "--outcome",
        choices=REPAIR_OUTCOMES,
        default="repaired",
        help="Round outcome (default: repaired)",
    )
    parser.add_argument("--summary", default="", help="Human-readable summary for the repair pass")
    parser.add_argument(
        "--duration-s", type=float, default=None, help="Optional round duration in seconds"
    )
    parser.add_argument("--json", action="store_true", help="Print one JSON object")
    parser.add_argument("--cwd", default=None, help="Directory inside the repo (default: cwd)")
    parser.add_argument("--store", default=None, metavar="DIR", help=_STORE_HELP)


def _plan(args: argparse.Namespace) -> int:
    from orchestra.canon.errors import RecordShapeError, StoreError
    from orchestra.canon.workspace import Access
    from orchestra.conductor.landing.repair_round import phase_head_revision, plan_repair_round
    from orchestra.tools.git import Git

    start = work_dir(args)
    project = open_project(args, start, Access.READ)
    failures = _read_failures(args.failures_file)
    try:
        records = project.records()
        head: str | None = None
        from orchestra.conductor.landing.landing import phase_place
        from orchestra.config.project_config import load_project_config
        from orchestra.score.planning.phase import current_phase_model

        if not Git(start).is_repository():
            raise ValueError("repair plan needs the phase worktree config")
        repo = Git(start).primary_checkout()
        phase_model = current_phase_model(args.phase, records)
        if phase_model is None:
            raise LookupError(f"phase {args.phase!r} not found")
        worktree = phase_place(phase_model, repo).worktree
        if failures is None:
            head = phase_head_revision(records, repo, args.phase)
            config = load_project_config(worktree)
        else:
            config = load_project_config(worktree if worktree.is_dir() else repo)
        plan = plan_repair_round(
            records,
            args.phase,
            failures=failures,
            head=head,
            max_rounds=args.max_rounds,
            contract_contradiction=args.contract_contradiction,
            config=config,
        )
    except (LookupError, OSError, RecordShapeError, RuntimeError, StoreError, ValueError) as exc:
        raise CommandError(f"{args.phase}: {exc}") from exc
    if args.json:
        emit_json(
            {
                "phase": plan.phase,
                "round": plan.round_number,
                "tripped": plan.breaker.tripped,
                "outcome": plan.breaker.outcome,
                "reason": plan.breaker.reason,
                "failure_fingerprints": list(plan.failure_fingerprints),
                "lanes": [
                    {
                        "name": lane.name,
                        "files": list(lane.files),
                        "requirements": list(lane.requirements),
                        "failure_fingerprints": [item.fingerprint for item in lane.failures],
                    }
                    for lane in plan.lanes
                ],
            }
        )
    elif plan.breaker.tripped:
        print(
            f"{plan.phase}: circuit breaker tripped ({plan.breaker.outcome}): {plan.breaker.reason}"
        )
    else:
        print(f"{plan.phase}: round {plan.round_number}, {len(plan.lanes)} lane(s)")
        for lane in plan.lanes:
            files = ", ".join(lane.files) if lane.files else "(full branch)"
            print(f"  {lane.name}: {files}")
    return 1 if plan.breaker.tripped else 0


def _start(args: argparse.Namespace, architecture_context: ArchitectureContext) -> int:
    from orchestra.canon.errors import RecordShapeError, StoreError
    from orchestra.canon.project import StoreBindingError
    from orchestra.canon.workspace import Access
    from orchestra.conductor.landing.repair_round import RepairRoundError, start_repair_round
    from orchestra.score.planning.artifacts import ArtifactError
    from orchestra.tools.errors import ToolError
    from orchestra.tools.git import Git

    start = work_dir(args)
    project = open_project(args, start, Access.READ)
    failures = _read_failures(args.failures_file)
    try:
        repo = Git(start).primary_checkout()
        result = start_repair_round(
            project,
            repo,
            args.phase,
            architecture_context=architecture_context,
            failures=failures,
            max_rounds=args.max_rounds,
            contract_contradiction=args.contract_contradiction,
        )
    except (
        ArtifactError,
        LookupError,
        OSError,
        RecordShapeError,
        RepairRoundError,
        RuntimeError,
        StoreBindingError,
        StoreError,
        ToolError,
        ValueError,
    ) as exc:
        raise CommandError(f"{args.phase}: {exc}") from exc
    if args.json:
        emit_json(
            {
                "phase": result.phase,
                "round": result.round_number,
                "base_revision": result.base_revision,
                "tripped": result.breaker.tripped,
                "outcome": result.breaker.outcome,
                "reason": result.breaker.reason,
                "lanes": [
                    {
                        "name": lane.name,
                        "write_root": lane.write_root,
                        "branch": lane.branch,
                        "files": list(lane.files),
                        "requirements": list(lane.requirements),
                        "failure_fingerprints": list(lane.failure_fingerprints),
                        "brief": lane.brief,
                    }
                    for lane in result.lanes
                ],
            }
        )
    elif result.breaker.tripped:
        print(
            f"{result.phase}: circuit breaker tripped ({result.breaker.outcome}): "
            f"{result.breaker.reason}"
        )
    else:
        for lane in result.lanes:
            print(f"## {lane.name} {lane.write_root} ({lane.branch})\n")
            print(lane.brief)
    return 1 if result.breaker.tripped else 0


def _end(args: argparse.Namespace) -> int:
    from orchestra.canon.errors import RecordShapeError, StoreError
    from orchestra.canon.project import StoreBindingError
    from orchestra.canon.workspace import Access
    from orchestra.conductor.landing.repair_round import RepairRoundError, end_repair_round
    from orchestra.tools.errors import ToolError
    from orchestra.tools.git import Git

    start = work_dir(args)
    project = open_project(args, start, Access.WRITE)
    try:
        repo = Git(start).primary_checkout()
        result = end_repair_round(
            project,
            repo,
            args.phase,
            round_number=args.round,
            base_revision=args.base_revision,
            lanes=args.lane,
            failure_fingerprints=args.fingerprint,
            addressed=args.addressed,
            outcome=args.outcome,
            summary=args.summary,
            duration_s=args.duration_s,
        )
    except (
        LookupError,
        OSError,
        RecordShapeError,
        RepairRoundError,
        RuntimeError,
        StoreBindingError,
        StoreError,
        ToolError,
        ValueError,
    ) as exc:
        raise CommandError(f"{args.phase}: {exc}") from exc
    if args.json:
        emit_json(
            {
                "phase": result.phase,
                "round": result.round_number,
                "base_revision": result.base_revision,
                "result_revision": result.result_revision,
                "lanes": list(result.lanes),
                "commits": list(result.commits),
                "merged_lanes": list(result.merged_lanes),
                "conflict_lane": result.conflict_lane,
                "preserved_lanes": [
                    {
                        "lane": item.lane,
                        "branch": item.branch,
                        "tip": item.tip,
                        "worktree": item.worktree,
                    }
                    for item in result.preserved_lanes
                ],
                "outcome": result.outcome,
                "record_id": result.record_id,
            }
        )
    elif result.conflict_lane:
        preserved = ""
        if result.preserved_lanes:
            branches = ", ".join(item.branch for item in result.preserved_lanes)
            preserved = f"; preserved branches: {branches}"
        print(
            f"{result.phase}: round {result.round_number} conflicted on {result.conflict_lane} "
            f"(recorded {result.record_id}, outcome={result.outcome}{preserved})"
        )
    else:
        print(
            f"{result.phase}: round {result.round_number} {result.outcome} "
            f"({result.record_id}, head {result.result_revision[:12]})"
        )
    return 1 if result.conflict_lane else 0


def commands(architecture_context: ArchitectureContext) -> list[Command]:
    return [
        Command(
            "repair",
            "Manage repair records and run delivery fix rounds",
            plumbing=True,
            children=(
                *record_commands(),
                Command(
                    "plan",
                    "Evaluate the convergence circuit breaker and cluster failures into parallel lanes",
                    configure=_configure_plan,
                    handle=_plan,
                ),
                Command(
                    "start",
                    "Prepare parallel lane worktrees and repair briefs for the next repair round",
                    configure=_configure_start,
                    handle=partial(_start, architecture_context=architecture_context),
                ),
                Command(
                    "end",
                    "Merge repair lanes into phase HEAD and record one conductor:repair-pass",
                    configure=_configure_end,
                    handle=_end,
                ),
            ),
        )
    ]
