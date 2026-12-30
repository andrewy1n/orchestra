from __future__ import annotations

import argparse
import sys
from functools import partial

from orchestra.conductor.cli.options import open_project, work_dir
from orchestra.tools.command_kit import Command, CommandError, emit_json


def _configure(parser: argparse.ArgumentParser, *, action: str) -> None:
    from orchestra.score.planning.repair import NO_FIX_RESOLUTIONS, PROOF_METHODS

    parser.add_argument("repair", metavar="TITLE" if action == "open" else "SLUG")
    parser.add_argument("--cwd")
    parser.add_argument("--store")
    parser.add_argument("--json", action="store_true")
    if action == "open":
        parser.add_argument("--slug")
        parser.add_argument("--source", default="manual")
        parser.add_argument("--observed", required=True)
        parser.add_argument("--expected", required=True)
        scope = parser.add_mutually_exclusive_group(required=True)
        scope.add_argument("--effort")
        scope.add_argument("--area")
        parser.add_argument("--repro")
        parser.add_argument("--cause")
        parser.add_argument("--proof", choices=PROOF_METHODS)
        parser.add_argument("--regression-test")
    elif action == "reproduce":
        what = parser.add_mutually_exclusive_group(required=True)
        what.add_argument("--test")
        what.add_argument("--command")
    elif action == "resolve":
        parser.add_argument("--resolution", required=True, choices=NO_FIX_RESOLUTIONS)
        parser.add_argument("--reason", required=True)
        parser.add_argument("--duplicate-of")
    elif action == "approve-exception":
        parser.add_argument("--reason", required=True)
    elif action == "sign-off":
        parser.add_argument("--phase", required=True)
        parser.add_argument("--reason", default="")


def _confirm(slug: str, action: str) -> None:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise CommandError(f"repair {action} needs an interactive terminal")
    print(f"Type {slug} to confirm {action}: ", end="", flush=True)
    if sys.stdin.readline().removesuffix("\n") != slug:
        raise CommandError("typed text does not match the repair slug")


def _handle(args: argparse.Namespace, *, action: str) -> int:
    from orchestra.canon.check_run import read_check_run
    from orchestra.canon.job import inside_job
    from orchestra.canon.types import JsonObject
    from orchestra.canon.workspace import Access
    from orchestra.conductor.landing.landing import landed_head
    from orchestra.conductor.phases.progress.repair_state import descent_covers, repair_stage
    from orchestra.conductor.verification import repair_records
    from orchestra.score.planning.repair import read_repair
    from orchestra.tools import Git
    from orchestra.tools.errors import OrchestraError
    from orchestra.tools.slug import title_slug

    if inside_job():
        raise CommandError("repair record commands are refused inside an agent job")
    if action in ("approve-exception", "sign-off"):
        _confirm(args.repair, action)
    root = work_dir(args).resolve()
    project = open_project(args, root, Access.WRITE)
    try:
        if action == "open":
            subject = args.slug or title_slug(args.repair)
            if not subject or title_slug(subject) != subject:
                raise ValueError("invalid repair slug")
            fields: JsonObject = {
                name: value
                for name in ("effort", "area", "repro", "cause", "proof", "regression_test")
                if (value := getattr(args, name)) is not None
            }
            record = repair_records.open_repair(
                project,
                subject,
                title=args.repair,
                source=args.source,
                observed=args.observed,
                expected=args.expected,
                fields=fields,
            )
        elif action == "reproduce":
            record = repair_records.reproduce(
                project, Git(root).root(), args.repair, test=args.test, command=args.command
            )
        elif action == "resolve":
            record = repair_records.resolve_repair(
                project, args.repair, args.resolution, args.reason, duplicate_of=args.duplicate_of
            )
        elif action == "approve-exception":
            approver = Git(root).text("config", "user.name")
            record = repair_records.approve_exception(
                project, args.repair, args.reason, approver=approver
            )
        else:
            git = Git(root)
            signer = git.text("config", "user.name")
            revision = landed_head(project.records(), args.phase)
            if revision is None:
                raise ValueError(f"phase {args.phase!r} has no published head to sign off")
            record = repair_records.sign_off(
                project,
                args.repair,
                phase=args.phase,
                revision=revision,
                signed_by=signer,
                reason=args.reason,
            )
    except (OrchestraError, OSError, ValueError) as error:
        raise CommandError(str(error)) from error
    if args.json:
        emit_json(record)
    else:
        print(f"{record['subject']} ({record['id']})")
        if action in ("open", "approve-exception", "resolve"):
            try:
                stage = repair_stage(
                    read_repair(record), project.records(), covers_for=descent_covers(root)
                )
            except (OrchestraError, OSError, ValueError) as error:
                raise CommandError(str(error)) from error
            print(stage.stage.replace("-", " "))
            if stage.reason:
                print(stage.reason)
            if stage.proof_failure:
                print(stage.proof_failure)
    if action == "reproduce" and read_check_run(record).result != "pass":
        return 1
    return 0


def _configure_prove(parser: argparse.ArgumentParser) -> None:
    parser.description = (
        "Run the regression test of each open linked repair of a phase on the head and on the "
        "base, and record one check-run for each. Delivery does the same at phase-verify."
    )
    parser.add_argument("--phase", required=True, help="Phase slug")
    parser.add_argument("--repair", default=None, help="Prove only this repair")
    parser.add_argument("--cwd")
    parser.add_argument("--store")
    parser.add_argument("--json", action="store_true")


def _prove(args: argparse.Namespace) -> int:
    from orchestra.canon.job import inside_job
    from orchestra.canon.workspace import Access
    from orchestra.conductor.landing.landing import phase_place
    from orchestra.conductor.verification.repair_proof import prove_repairs
    from orchestra.config.project_config import load_project_config
    from orchestra.score.planning.phase import current_phase_model
    from orchestra.tools import Git
    from orchestra.tools.errors import OrchestraError
    from orchestra.tuner.meta.runner import meta_runner

    if inside_job():
        raise CommandError("repair record commands are refused inside an agent job")
    root = work_dir(args).resolve()
    project = open_project(args, root, Access.WRITE)
    try:
        phase = current_phase_model(args.phase, project.records())
        if phase is None:
            raise ValueError(f"phase {args.phase!r} not found")
        place = phase_place(phase, Git(root).primary_checkout())
        if not place.worktree.is_dir():
            raise ValueError(f"phase worktree {place.worktree} is missing")
        head = Git(place.worktree).head()
        runner = meta_runner(load_project_config(place.worktree))
        proved = prove_repairs(
            project, phase, place.worktree, place.base, head, runner, only=args.repair
        )
    except (OrchestraError, OSError, ValueError) as error:
        raise CommandError(str(error)) from error
    if args.json:
        emit_json(
            [
                {
                    "repair": item.repair,
                    "passed": item.passed,
                    "reason": item.reason,
                    "reused": item.reused,
                }
                for item in proved
            ]
        )
    else:
        for item in proved:
            verdict = "proved" if item.passed else f"not proved ({item.reason or 'failed'})"
            print(f"{item.repair}: {verdict}{' (recorded earlier)' if item.reused else ''}")
    return 0 if all(item.passed for item in proved) else 1


def record_commands() -> tuple[Command, ...]:
    prove = Command(
        "prove",
        "Run the regression proof of the repairs of a phase",
        configure=_configure_prove,
        handle=_prove,
    )
    return (prove, *_record_commands())


def _record_commands() -> tuple[Command, ...]:
    return tuple(
        Command(
            name,
            help_text,
            configure=partial(_configure, action=name),
            handle=partial(_handle, action=name),
        )
        for name, help_text in (
            ("open", "Open a repair record"),
            ("reproduce", "Run and record a repair reproduction"),
            ("approve-exception", "Approve a repair exception"),
            ("sign-off", "Sign off repair proof at the phase HEAD"),
            ("resolve", "Close a repair without a fix"),
        )
    )
