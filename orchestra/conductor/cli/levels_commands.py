"""Handlers for `orchestra levels`."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from orchestra.conductor.cli import levels_init
from orchestra.conductor.cli.options import open_project, store_path, work_dir
from orchestra.tools.command_kit import Command, CommandError, emit_json

if TYPE_CHECKING:
    from orchestra.conductor.verification.levels.runner import CheckOutcome

_RUNNING_EXIT = 3
_AWAITING_EXIT = 4
_DIFF_FLAGS = ("revision", "base", "phase", "store")


def _failures() -> tuple[type[Exception], ...]:
    from orchestra.canon.errors import StoreError
    from orchestra.canon.project import StoreBindingError

    return (OSError, RuntimeError, StoreBindingError, StoreError, ValueError)


def _cwd(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--cwd", default=None, help="Project root (default: cwd)")


def _store(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--store", default=None, metavar="DIR", help="Store repo root")


def _record_options(parser: argparse.ArgumentParser) -> None:
    _store(parser)
    parser.add_argument("--phase", default=None, help="Subject the check-runs attach to")
    parser.add_argument("--effort", default=None, help="Effort slug for the check-runs")


def _configure_parity(parser: argparse.ArgumentParser) -> None:
    _cwd(parser)


def _configure_trigger(parser: argparse.ArgumentParser) -> None:
    _cwd(parser)
    parser.add_argument("--trigger", required=True, help="Trigger whose levels run")
    _diff_options(parser)


def _diff_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--revision", default=None, help="Revision to stamp (default: HEAD)")
    parser.add_argument("--base", default=None, help="Base ref for scoped diffs")
    parser.add_argument("--phase", default=None, help="Phase whose Landing base is the diff base")
    _store(parser)


def _configure_run(parser: argparse.ArgumentParser) -> None:
    _cwd(parser)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--trigger", help="Trigger whose levels run")
    selection.add_argument("--check", help="One catalog check to run without records")
    selection.add_argument("--level", help="One level to run without a phase or records")
    parser.add_argument("--bundle", default=None, help="Signed result bundle to write")
    parser.add_argument("--key", default=None, help="SSH private key that signs the bundle")
    _diff_options(parser)


def _configure_baseline(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("check", help="SARIF check whose baseline is rewritten")
    _cwd(parser)


def _configure_quarantine(parser: argparse.ArgumentParser) -> None:
    _cwd(parser)
    _store(parser)
    parser.add_argument("--check", required=True, help="Catalog check to quarantine")
    parser.add_argument("--reason", required=True, help="Why the check is quarantined")
    parser.add_argument("--expires", required=True, help="Last active UTC date, YYYY-MM-DD")
    parser.add_argument("--approver", required=True, help="Human who approves and signs")
    parser.add_argument("--key", required=True, help="SSH private key of the approver")


def _configure_run_id(parser: argparse.ArgumentParser) -> None:
    _cwd(parser)
    parser.add_argument("--run-id", required=True)


def _configure_collect(parser: argparse.ArgumentParser) -> None:
    _configure_run_id(parser)
    _record_options(parser)


def _configure_record(parser: argparse.ArgumentParser) -> None:
    _cwd(parser)
    _record_options(parser)
    parser.add_argument("--check", required=True, help="Check id of an input plugin")
    parser.add_argument("--input", required=True, help="File holding the plugin input")
    parser.add_argument("--trigger", required=True)
    parser.add_argument("--revision", default=None)


def _revision(args: argparse.Namespace, root: Path) -> str:
    from orchestra.tools import Git

    if args.revision:
        return str(args.revision)
    head = Git(root).head()
    if not head:
        raise ValueError("cannot resolve HEAD; pass --revision")
    return head


def _required(args: argparse.Namespace, name: str) -> str:
    value = getattr(args, name)
    if not value:
        raise CommandError(f"--{name} is required")
    return str(value)


def _phase_base(args: argparse.Namespace, root: Path) -> str:
    from orchestra.canon.workspace import Access
    from orchestra.conductor.landing.landing import landing_base

    try:
        return landing_base(open_project(args, root, Access.READ), str(args.phase))
    except ValueError as exc:
        raise CommandError(str(exc)) from exc


def _base(args: argparse.Namespace, root: Path) -> str | None:
    from orchestra.conductor.verification.levels.runner import BASE_DIFF_TRIGGERS

    if args.base:
        return str(args.base)
    if args.trigger not in BASE_DIFF_TRIGGERS:
        return None
    if not args.phase:
        raise CommandError(f"--base or --phase is required for trigger {args.trigger}")
    return _phase_base(args, root)


def _calibration(args: argparse.Namespace, root: Path) -> tuple[str | None, str | None]:
    from orchestra.canon.workspace import Access
    from orchestra.conductor.verification.levels.calibration import phase_calibration

    if not args.phase:
        return None, None
    return phase_calibration(open_project(args, root, Access.READ).records(), str(args.phase))


def _selection(args: argparse.Namespace, root: Path) -> tuple[str, str | None]:
    from orchestra.conductor.verification.levels.runner import BASE_DIFF_TRIGGERS, runnable_level

    if args.level is None:
        return str(args.trigger), _base(args, root)
    trigger = runnable_level(root, args.level).trigger
    if trigger in BASE_DIFF_TRIGGERS and not args.base:
        raise CommandError(f"--base is required for level {args.level}")
    return trigger, args.base


def _require_bundle_flags(args: argparse.Namespace) -> None:
    if (args.bundle is None) != (args.key is None):
        raise CommandError("levels run takes --bundle and --key together")
    if args.bundle is not None and args.level is None:
        raise CommandError("levels run --bundle needs --level")


def _warnings(root: Path) -> list[str]:
    from orchestra.config.project_config import load_project_config
    from orchestra.tuner.catalog.select import validate_catalog

    try:
        found = list(validate_catalog(load_project_config(root)))
    except _failures() as exc:
        raise CommandError(str(exc)) from exc
    for warning in found:
        print(f"warning: {warning}", file=sys.stderr)
    return found


def _parity(args: argparse.Namespace) -> int:
    # pyyaml is a dev dependency, so an installed orchestra cannot import it at startup.
    try:
        import yaml

        from orchestra.conductor.landing import ci_parity
    except ModuleNotFoundError as error:
        if error.name != "yaml":
            raise
        raise CommandError("levels parity needs pyyaml; run it from a dev environment") from error
    warnings = _warnings(work_dir(args))
    try:
        found = ci_parity.problems(work_dir(args))
    except (OSError, ValueError, yaml.YAMLError) as error:
        raise CommandError(f"cannot check CI parity: {error}") from error
    emit_json({"ok": not found, "problems": found, "warnings": warnings})
    return 1 if found else 0


def _runs_plugin(root: Path, check_id: str) -> bool:
    from orchestra.config.project_config import load_project_config

    try:
        check = load_project_config(root).checks.get(check_id)
    except _failures() as exc:
        raise CommandError(str(exc)) from exc
    return check is not None and check.plugin is not None


def _refuse_ignored_flags(args: argparse.Namespace, root: Path) -> None:
    if args.phase and _runs_plugin(root, args.check):
        return
    given = [f"--{name}" for name in _DIFF_FLAGS if getattr(args, name) is not None]
    if given:
        raise CommandError(f"levels run --check does not take {', '.join(given)}")


def _run_single(args: argparse.Namespace, root: Path, warnings: list[str]) -> int:
    from orchestra.conductor.verification.levels.runner import PASS, run_single
    from orchestra.conductor.verification.levels.worker import outcome_to_json

    check = str(args.check)
    try:
        if args.phase:
            kind, domain = _calibration(args, root)
            outcome = run_single(
                root,
                check,
                revision=_revision(args, root),
                base=args.base or _phase_base(args, root),
                phase=str(args.phase),
                kind=kind,
                domain=domain,
            )
        else:
            outcome = run_single(root, check)
    except _failures() as exc:
        raise CommandError(str(exc)) from exc
    _warn_stale(outcome, warnings)
    passed = outcome.status == PASS
    if outcome.reason:
        print(f"{outcome.check_id}: {outcome.reason}", file=sys.stderr)
    emit_json(
        {"ok": passed, "check": check, "results": [outcome_to_json(outcome)], "warnings": warnings}
    )
    return 0 if passed else 1


def _warn_stale(outcome: CheckOutcome, warnings: list[str]) -> None:
    for entry in outcome.stale_baseline:
        warning = f"{outcome.check_id} baseline entry no longer occurs: {entry}"
        warnings.append(warning)
        print(f"warning: {warning}", file=sys.stderr)


def _baseline(args: argparse.Namespace) -> int:
    from orchestra.conductor.verification.levels.sarif_check import rewrite_baseline
    from orchestra.config.project_config import load_project_config

    root = work_dir(args).resolve()
    try:
        check = load_project_config(root).checks.get(args.check)
        if check is None:
            raise ValueError(f"unknown check: {args.check}")
        if not check.sarif:
            raise ValueError(f"check {args.check} is not a sarif check")
        findings = rewrite_baseline(root, args.check)
    except _failures() as exc:
        raise CommandError(f"cannot rewrite the baseline: {type(exc).__name__}: {exc}") from exc
    emit_json({"ok": True, "op": "levels-baseline", "check": args.check, "findings": findings})
    return 0


def _quarantine(args: argparse.Namespace) -> int:
    from orchestra.canon.workspace import Access
    from orchestra.conductor.verification.levels import quarantine
    from orchestra.config.project_config import load_project_config

    root = work_dir(args).resolve()
    try:
        payload = quarantine.quarantine_payload(
            load_project_config(root),
            check=args.check,
            reason=args.reason,
            approver=args.approver,
            expires=args.expires,
        )
        quarantine.require_trusted_line(root, args.approver)
        project = open_project(args, root, Access.WRITE)
        quarantine.confirm_on_terminal(args.check)
        payload = quarantine.sign_quarantine(payload, Path(args.key))
        quarantine.require_verified_signature(root, payload)
        record = quarantine.write_quarantine(project, args.check, payload)
    except _failures() as exc:
        raise CommandError(str(exc)) from exc
    emit_json({"ok": True, "op": "levels-quarantine", "record": record})
    return 0


def _run(args: argparse.Namespace) -> int:
    from orchestra.conductor.verification.levels import quarantine
    from orchestra.conductor.verification.levels.level_bundle import (
        require_clean_head,
        write_level_bundle,
    )
    from orchestra.conductor.verification.levels.runner import (
        AWAITING_INPUT,
        COMMIT_TRIGGER,
        PASS,
        SKIP,
        run_trigger,
    )
    from orchestra.conductor.verification.levels.worker import outcome_to_json, timing_to_json

    _require_bundle_flags(args)
    root = work_dir(args)
    if args.check:
        _refuse_ignored_flags(args, root)
    if args.level is not None and args.phase is not None:
        raise CommandError("levels run --level does not take --phase")
    warnings = _warnings(root)
    if args.check:
        return _run_single(args, root, warnings)
    try:
        trigger, base = _selection(args, root)
        revision = _revision(args, root)
        if args.bundle is not None:
            revision = require_clean_head(root, revision)
        kind, domain = _calibration(args, root)
        finished = run_trigger(
            root,
            trigger,
            revision,
            base=base,
            quarantined=quarantine.read_quarantined(root, store_path(args)),
            level=args.level,
            kind=kind,
            domain=domain,
        )
        if args.bundle is not None:
            write_level_bundle(
                root,
                finished,
                level=str(args.level),
                trigger=trigger,
                revision=revision,
                key=Path(args.key).expanduser(),
                out=Path(args.bundle),
            )
    except _failures() as exc:
        raise CommandError(str(exc)) from exc
    if trigger == COMMIT_TRIGGER:
        for outcome in finished.outcomes:
            print(f"{outcome.check_id}: {outcome.status}", file=sys.stderr)
            if outcome.gate != "block" and outcome.status not in (PASS, SKIP):
                print(
                    f"warning: advisory check {outcome.check_id} {outcome.status}", file=sys.stderr
                )
    for outcome in finished.outcomes:
        _warn_stale(outcome, warnings)
        if outcome.status not in (PASS, SKIP) and outcome.output_tail:
            print(f"{outcome.check_id}: {outcome.status}\n{outcome.output_tail}", file=sys.stderr)
    awaiting = any(o.status == AWAITING_INPUT for o in finished.outcomes)
    failed = finished.blocked or (args.level is not None and awaiting)
    named = {} if args.level is None else {"level": args.level}
    if args.bundle is not None:
        named["bundle"] = args.bundle
    results = [outcome_to_json(o) for o in finished.outcomes]
    emit_json(
        {
            "ok": not failed,
            "trigger": trigger,
            **named,
            "results": results,
            "levels": [timing_to_json(t) for t in finished.levels],
            "warnings": warnings,
        }
    )
    return 1 if failed else 0


def _start(args: argparse.Namespace) -> int:
    from orchestra.conductor.verification.levels import job

    root = work_dir(args).resolve()
    warnings = _warnings(root)
    try:
        kind, domain = _calibration(args, root)
        run_id = job.start(
            root,
            args.trigger,
            _revision(args, root),
            _base(args, root),
            store_path(args),
            kind=kind,
            domain=domain,
            phase=args.phase,
        )
    except _failures() as exc:
        raise CommandError(str(exc)) from exc
    emit_json(
        {
            "ok": True,
            "op": "levels-start",
            "run_id": run_id,
            "trigger": args.trigger,
            "warnings": warnings,
        }
    )
    return 0


def _poll(args: argparse.Namespace) -> int:
    from orchestra.conductor.verification.levels import job

    try:
        state = job.poll(work_dir(args).resolve(), args.run_id)
    except _failures() as exc:
        raise CommandError(str(exc)) from exc
    emit_json(state)
    return _RUNNING_EXIT if state["state"] == job.RUNNING else 0


def _cancel(args: argparse.Namespace) -> int:
    from orchestra.conductor.verification.levels import job

    try:
        state = job.cancel(work_dir(args).resolve(), args.run_id)
    except _failures() as exc:
        raise CommandError(str(exc)) from exc
    emit_json({"ok": True, "op": "levels-cancel", "run_id": args.run_id, "state": state})
    return 0


def _stats(args: argparse.Namespace) -> int:
    from orchestra.canon.workspace import Access
    from orchestra.config.project_config import load_project_config
    from orchestra.tuner.evidence.level_stats import check_stats

    root = work_dir(args).resolve()
    try:
        config = load_project_config(root)
        records = open_project(args, root, Access.READ).records()
        found = check_stats(records, config, root)
    except _failures() as exc:
        raise CommandError(f"cannot read level stats: {type(exc).__name__}: {exc}") from exc
    emit_json({"ok": True, "checks": {name: stats.to_json() for name, stats in found.items()}})
    return 0


def _configure_stats(parser: argparse.ArgumentParser) -> None:
    _cwd(parser)
    _store(parser)


def _collect(args: argparse.Namespace) -> int:
    from orchestra.canon.workspace import Access
    from orchestra.conductor.verification.levels import job
    from orchestra.conductor.verification.levels.collect import collect_run

    root = work_dir(args).resolve()
    phase = _required(args, "phase")
    effort = _required(args, "effort")
    try:
        state = job.poll(root, args.run_id)
        if state["state"] == job.RUNNING:
            emit_json(state)
            return _RUNNING_EXIT
        if state.get("reason") != "completed":
            emit_json({**state, "ok": False})
            return 2
        project = open_project(args, root, Access.WRITE)
        collected = collect_run(project, root, args.run_id, state, phase=phase, effort=effort)
    except _failures() as exc:
        raise CommandError(str(exc)) from exc
    emit_json(
        {
            "ok": not collected.blocked and not collected.pending,
            "op": "levels-collect",
            "run_id": args.run_id,
            "results": collected.results,
            "levels": state.get("levels", []),
            "awaiting_input": list(collected.awaiting),
            "records": collected.records,
        }
    )
    if collected.blocked:
        return 1
    return _AWAITING_EXIT if collected.pending else 0


def _refuse_visual_review(args: argparse.Namespace, root: Path, phase: str, revision: str) -> None:
    from orchestra.canon.workspace import Access
    from orchestra.conductor.landing.landing import landing_base
    from orchestra.conductor.verification.evidence.head_evidence import is_review_check
    from orchestra.conductor.verification.review.review_brief import visual_applies
    from orchestra.config.project_config import load_project_config

    config = load_project_config(root)
    check = config.checks.get(args.check)
    if check is None or not is_review_check(check) or config.review.visual is None:
        return
    base = landing_base(open_project(args, root, Access.READ), phase)
    if visual_applies(root, config, base=base, phase_head=revision):
        raise ValueError(
            f"phase {phase} needs a visual review, and this command has no visual evidence; "
            f"run `orchestra deliver start {phase}`"
        )


def _record(args: argparse.Namespace) -> int:
    from orchestra.canon.workspace import Access
    from orchestra.conductor.verification.levels.record_input import record_input_check

    root = work_dir(args).resolve()
    phase = _required(args, "phase")
    effort = _required(args, "effort")
    try:
        revision = _revision(args, root)
        _refuse_visual_review(args, root, phase, revision)
        recorded = record_input_check(
            root,
            check_id=args.check,
            trigger=args.trigger,
            revision=revision,
            text=Path(args.input).expanduser().read_text(encoding="utf-8"),
            phase=phase,
            effort=effort,
            open_project=lambda: open_project(args, root, Access.WRITE),
        )
    except _failures() as exc:
        raise CommandError(str(exc)) from exc
    emit_json({"ok": True, "op": "levels-record", "record": recorded.record})
    return 0 if recorded.passed else 1


def commands(extensions: tuple[Command, ...] = ()) -> list[Command]:
    return [
        Command(
            "levels",
            "Level checks and CI parity",
            children=(
                Command(
                    "init",
                    "Propose a starting check catalog for this repo",
                    levels_init.configure,
                    levels_init.handle,
                ),
                Command("run", "Run a trigger, a level, or one check inline", _configure_run, _run),
                Command(
                    "baseline",
                    "Rewrite a SARIF check's baseline from its latest run",
                    _configure_baseline,
                    _baseline,
                ),
                Command(
                    "quarantine",
                    "Run a check as advisory through a date, on typed human approval",
                    _configure_quarantine,
                    _quarantine,
                ),
                Command(
                    "start",
                    "Start a trigger's checks in a detached worker",
                    _configure_trigger,
                    _start,
                ),
                Command("poll", "Report whether a detached run finished", _configure_run_id, _poll),
                Command(
                    "collect",
                    "Return a finished run's results and write its check-runs",
                    _configure_collect,
                    _collect,
                ),
                Command("cancel", "Stop a detached run", _configure_run_id, _cancel),
                Command(
                    "record",
                    "Run an input plugin check on a file and write its check-run",
                    _configure_record,
                    _record,
                ),
                Command(
                    "stats",
                    "Report runtime, fail, flake and catch rates per check",
                    _configure_stats,
                    _stats,
                ),
                Command(
                    "parity",
                    "Fail when the CI workflow and the check catalog disagree",
                    configure=_configure_parity,
                    handle=_parity,
                ),
                *extensions,
            ),
        )
    ]
