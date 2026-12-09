"""Handlers for `orchestra levels`."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from orchestra.canon.errors import StoreError
from orchestra.canon.extensions import resolve_plugin
from orchestra.canon.project import Record, StoreBindingError
from orchestra.canon.project_config import load_project_config
from orchestra.canon.types import JsonObject, get_list
from orchestra.canon.workspace import Access
from orchestra.conductor.cli import levels_init
from orchestra.conductor.cli.options import open_project, store_path, work_dir
from orchestra.conductor.landing.landing import landing_base
from orchestra.conductor.verification.levels import job, quarantine
from orchestra.conductor.verification.levels.level_bundle import (
    require_clean_head,
    write_level_bundle,
)
from orchestra.conductor.verification.levels.records import RESULT_BY_STATUS, write_check_run
from orchestra.conductor.verification.levels.runner import (
    AWAITING_INPUT,
    BASE_DIFF_TRIGGERS,
    COMMIT_TRIGGER,
    PASS,
    SKIP,
    CheckOutcome,
    run_single,
    run_trigger,
    runnable_level,
)
from orchestra.conductor.verification.levels.sarif_check import rewrite_baseline
from orchestra.conductor.verification.levels.worker import outcome_to_json, timing_to_json
from orchestra.score.planning.blueprint import current_blueprint
from orchestra.score.planning.effort import current_effort
from orchestra.score.planning.phase import current_phase_model
from orchestra.tools import Git
from orchestra.tools.command_kit import Command, CommandError, emit_json
from orchestra.tuner.catalog.select import select_checks, validate_catalog
from orchestra.tuner.evidence.level_stats import check_stats
from orchestra.tuner.evidence.quarantine import QUARANTINE_TYPE
from orchestra.tuner.plugins.api import BuiltinPlugin, PluginContext
from orchestra.tuner.plugins.technique import validate_technique_result

_FAILURES = (OSError, RuntimeError, StoreBindingError, StoreError, ValueError)
_RUNNING_EXIT = 3
_DIFF_FLAGS = ("revision", "base", "phase", "store")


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


def _texts(item: JsonObject, key: str) -> tuple[str, ...]:
    return tuple(str(value) for value in get_list(item, key) or [])


def _revision(args: argparse.Namespace, root: Path) -> str:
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


def _base(args: argparse.Namespace, root: Path) -> str | None:
    if args.base:
        return str(args.base)
    if args.trigger not in BASE_DIFF_TRIGGERS:
        return None
    if not args.phase:
        raise CommandError(f"--base or --phase is required for trigger {args.trigger}")
    try:
        return landing_base(open_project(args, root, Access.READ), str(args.phase))
    except ValueError as exc:
        raise CommandError(str(exc)) from exc


def _calibration(args: argparse.Namespace, root: Path) -> tuple[str | None, str | None]:
    if not args.phase:
        return None, None
    records = open_project(args, root, Access.READ).records()
    phase = current_phase_model(str(args.phase), records)
    if phase is None:
        raise ValueError(f"phase {args.phase!r} not found")
    effort = current_effort(records, phase.effort)
    if effort is None:
        raise ValueError(f"effort {phase.effort!r} not found for phase {phase.subject!r}")
    blueprint = current_blueprint(records, phase.subject)
    return effort.kind, blueprint.domain if blueprint is not None else None


def _selection(args: argparse.Namespace, root: Path) -> tuple[str, str | None]:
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
    try:
        found = list(validate_catalog(load_project_config(root)))
    except _FAILURES as exc:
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


def _refuse_ignored_flags(args: argparse.Namespace) -> None:
    given = [f"--{name}" for name in _DIFF_FLAGS if getattr(args, name) is not None]
    if given:
        raise CommandError(f"levels run --check does not take {', '.join(given)}")


def _run_single(root: Path, check: str, warnings: list[str]) -> int:
    try:
        outcome = run_single(root, check)
    except _FAILURES as exc:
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
    root = work_dir(args).resolve()
    try:
        check = load_project_config(root).checks.get(args.check)
        if check is None:
            raise ValueError(f"unknown check: {args.check}")
        if not check.sarif:
            raise ValueError(f"check {args.check} is not a sarif check")
        findings = rewrite_baseline(root, args.check)
    except _FAILURES as exc:
        raise CommandError(f"cannot rewrite the baseline: {type(exc).__name__}: {exc}") from exc
    emit_json({"ok": True, "op": "levels-baseline", "check": args.check, "findings": findings})
    return 0


def _quarantine(args: argparse.Namespace) -> int:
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
    except _FAILURES as exc:
        raise CommandError(str(exc)) from exc
    emit_json({"ok": True, "op": "levels-quarantine", "record": record})
    return 0


def _run(args: argparse.Namespace) -> int:
    _require_bundle_flags(args)
    if args.check:
        _refuse_ignored_flags(args)
    if args.level is not None and args.phase is not None:
        raise CommandError("levels run --level does not take --phase")
    root = work_dir(args)
    warnings = _warnings(root)
    if args.check:
        return _run_single(root, args.check, warnings)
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
    except _FAILURES as exc:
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
        )
    except _FAILURES as exc:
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
    try:
        state = job.poll(work_dir(args).resolve(), args.run_id)
    except _FAILURES as exc:
        raise CommandError(str(exc)) from exc
    emit_json(state)
    return _RUNNING_EXIT if state["state"] == job.RUNNING else 0


def _cancel(args: argparse.Namespace) -> int:
    try:
        state = job.cancel(work_dir(args).resolve(), args.run_id)
    except _FAILURES as exc:
        raise CommandError(str(exc)) from exc
    emit_json({"ok": True, "op": "levels-cancel", "run_id": args.run_id, "state": state})
    return 0


def _stats(args: argparse.Namespace) -> int:
    root = work_dir(args).resolve()
    try:
        config = load_project_config(root)
        records = open_project(args, root, Access.READ).records()
        found = check_stats(records, config, root)
    except _FAILURES as exc:
        raise CommandError(f"cannot read level stats: {type(exc).__name__}: {exc}") from exc
    emit_json({"ok": True, "checks": {name: stats.to_json() for name, stats in found.items()}})
    return 0


def _configure_stats(parser: argparse.ArgumentParser) -> None:
    _cwd(parser)
    _store(parser)


def _collected_gate(item: JsonObject, gates: dict[str, str], quarantined: frozenset[str]) -> str:
    check_id = str(item["check_id"])
    ran_advisory = item["gate"] == "advise" or check_id in quarantined
    return "advise" if ran_advisory and gates.get(check_id) == "advise" else "block"


def _collect(args: argparse.Namespace) -> int:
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
        request = job.read_request(root, args.run_id)
        config = load_project_config(root)
        project = open_project(args, root, Access.WRITE)
        quarantined = quarantine.quarantined_from(root, lambda: project.list(QUARANTINE_TYPE))
        gates = {
            s.check.id: s.gate for s in select_checks(config, str(request["trigger"]), quarantined)
        }
        results = get_list(state, "results") or []
        records: list[Record] = []
        awaiting: list[str] = []
        blocked = False
        for item in results:
            if not isinstance(item, dict):
                continue
            item["gate"] = _collected_gate(item, gates, quarantined)
            body = item.pop("body", "")
            status = str(item["status"])
            blocked = blocked or (item["gate"] == "block" and status not in (PASS, SKIP))
            if status == AWAITING_INPUT:
                awaiting.append(str(item["check_id"]))
            if status not in RESULT_BY_STATUS:
                continue
            levels = get_list(item, "levels") or []
            exit_code = item["exit_code"]
            duration = item["duration_s"]
            found = item.get("new_findings")
            attempts = item.get("attempts")
            records.append(
                write_check_run(
                    project,
                    phase=phase,
                    effort=effort,
                    check=config.checks[str(item["check_id"])],
                    trigger=str(request["trigger"]),
                    levels=tuple(str(level) for level in levels),
                    revision=str(request["revision"]),
                    result=RESULT_BY_STATUS[status],
                    exit_code=exit_code if isinstance(exit_code, int) else None,
                    duration_s=float(duration) if isinstance(duration, (int, float)) else None,
                    timed_out=bool(item["timed_out"]),
                    body=body if isinstance(body, str) else "",
                    skip_reason=str(item["reason"]) if status == SKIP else None,
                    new_findings=found if isinstance(found, int) else None,
                    new_fingerprints=_texts(item, "new_fingerprints"),
                    stale_baseline=_texts(item, "stale_baseline"),
                    attempts=attempts if isinstance(attempts, int) else None,
                    flaky=item.get("flaky") is True,
                )
            )
    except _FAILURES as exc:
        raise CommandError(str(exc)) from exc
    emit_json(
        {
            "ok": not blocked,
            "op": "levels-collect",
            "run_id": args.run_id,
            "results": results,
            "levels": state.get("levels", []),
            "awaiting_input": awaiting,
            "records": records,
        }
    )
    return 1 if blocked else 0


def _record(args: argparse.Namespace) -> int:
    root = work_dir(args).resolve()
    phase = _required(args, "phase")
    effort = _required(args, "effort")
    try:
        config = load_project_config(root)
        check = config.checks.get(args.check)
        if check is None:
            raise ValueError(f"unknown check: {args.check}")
        if check.plugin is None:
            raise ValueError(f"check {args.check} is not an input plugin")
        levels = tuple(
            level.name
            for level in config.levels.values()
            if level.trigger == args.trigger and check.id in level.checks
        )
        if not levels:
            raise ValueError(f"check {args.check} is in no level bound to {args.trigger}")
        revision = _revision(args, root)
        factory = resolve_plugin("tuner.verify", check.plugin).load()
        if not callable(factory):
            raise ValueError(f"plugin {check.plugin} is not constructible")
        plugin = factory()
        if not isinstance(plugin, BuiltinPlugin):
            raise ValueError(f"plugin {check.plugin} has no run method")
        plugin.validate_config(config)
        text = Path(args.input).expanduser().read_text(encoding="utf-8")
        technique = validate_technique_result(
            plugin,
            plugin.run(
                config,
                PluginContext(
                    root=root,
                    stage="phase",
                    revision=revision,
                    kind=None,
                    domain=None,
                    reviewer_output=text,
                ),
            ),
        )
        project = open_project(args, root, Access.WRITE)
        record = write_check_run(
            project,
            phase=phase,
            effort=effort,
            check=check,
            trigger=args.trigger,
            levels=levels,
            revision=revision,
            result="pass" if technique.verdict == "pass" else "fail",
            body=text,
        )
    except _FAILURES as exc:
        raise CommandError(str(exc)) from exc
    emit_json({"ok": True, "op": "levels-record", "record": record})
    return 0 if technique.verdict == "pass" else 1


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
