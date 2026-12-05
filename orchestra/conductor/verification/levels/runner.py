from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import Protocol

from orchestra.canon.errors import StoreError
from orchestra.canon.extensions import resolve_plugin
from orchestra.canon.project_config import (
    DEFAULT_GATE,
    CheckSpec,
    LevelSpec,
    ProjectConfig,
    load_project_config,
)
from orchestra.canon.types import Record
from orchestra.conductor.verification.analyze_technique import stage_records
from orchestra.conductor.verification.levels.sarif_check import (
    SarifVerdict,
    discard_report,
    judge_sarif,
)
from orchestra.score.lookups import current_phase
from orchestra.tools import Git, RunTimeout, run_subprocess
from orchestra.tools.errors import ToolError
from orchestra.tuner.catalog import SelectedCheck, expand_files, paths_in_scope, select_checks
from orchestra.tuner.catalog.scope import FILES_PLACEHOLDER
from orchestra.tuner.evidence.digests import execution_digest, scope_digest
from orchestra.tuner.evidence.levels import TIMEOUT_EXIT_CODE
from orchestra.tuner.evidence.record_facts import check_run_payload
from orchestra.tuner.evidence.reuse import find_reusable
from orchestra.tuner.plugins.api import AnalysisStage, BuiltinPlugin, PluginContext
from orchestra.tuner.plugins.technique import TechniqueResult, validate_technique_result

PASS = "pass"
FAIL = "fail"
TIMEOUT = "timeout"
AWAITING_INPUT = "awaiting-input"
SKIP = "skip"
LAND_TRIGGER = "land"
COMMIT_TRIGGER = "commit"
BASE_DIFF_TRIGGERS = frozenset({"task-close", "phase-verify"})
CHANGED_PATH_TRIGGERS = BASE_DIFF_TRIGGERS | {COMMIT_TRIGGER}
INPUT_KINDS = frozenset({"human", "review"})
APPROVE_STAGES: Mapping[str, AnalysisStage] = {
    "spec-approve": "spec",
    "design-approve": "design",
    "plan-approve": "plan",
}


@dataclass(frozen=True)
class Unavailable:
    reason: str


class _Completed(Protocol):
    @property
    def returncode(self) -> int: ...


Runner = Callable[..., _Completed]


@dataclass(frozen=True)
class CheckOutcome:
    check_id: str
    status: str
    gate: str
    levels: tuple[str, ...]
    exit_code: int | None
    duration_s: float
    timed_out: bool = False
    reason: str = ""
    execution_digest: str | None = None
    scope_digest: str | None = None
    reused_from: str | None = None
    output_tail: str = ""
    new_findings: int | None = None
    new_fingerprints: tuple[str, ...] = ()
    stale_baseline: tuple[str, ...] = ()
    attempts: int | None = None
    flaky: bool = False


class ReuseLookupError(RuntimeError):
    pass


@dataclass(frozen=True)
class Reuse:
    lookup: Callable[[str], Sequence[Record]]
    signers: bytes = b""
    python: str | None = None


@dataclass(frozen=True)
class LevelTiming:
    name: str
    duration_s: float
    budget_s: int
    over_budget: bool


@dataclass(frozen=True)
class TriggerRun:
    outcomes: tuple[CheckOutcome, ...]
    levels: tuple[LevelTiming, ...]

    @property
    def blocked(self) -> bool:
        return any(o.gate == "block" and o.status not in (PASS, SKIP) for o in self.outcomes)


def _shell(command: str, *, cwd: Path, env: Mapping[str, str], timeout: int) -> _Completed:
    return run_subprocess(
        ["sh", "-c", command],
        cwd=cwd,
        input=None,
        timeout=timeout,
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


def run_check(
    root: Path,
    selected: SelectedCheck,
    env: Mapping[str, str],
    runner: Runner,
    paths: Callable[[], Sequence[str] | Unavailable] | None = None,
    reuse: Reuse | None = None,
    revision: str = "",
    record_check: Callable[[str], TechniqueResult] | None = None,
    edited: str | None = None,
) -> CheckOutcome:
    check = selected.check
    exits: list[int] = []
    verdicts: list[SarifVerdict] = []
    tried: list[int] = []

    def outcome(
        status: str,
        exit_code: int | None,
        started: float,
        timed_out: bool = False,
        reason: str = "",
        digests: tuple[str, str] | None = None,
        reused_from: str | None = None,
        output: str = "",
    ):
        verdict = verdicts[-1] if verdicts else None
        return CheckOutcome(
            check_id=check.id,
            status=status,
            gate=selected.gate,
            levels=selected.levels,
            exit_code=exit_code,
            duration_s=time.monotonic() - started,
            timed_out=timed_out,
            reason=verdict.reason if verdict else reason,
            execution_digest=digests[0] if digests else None,
            scope_digest=digests[1] if digests else None,
            reused_from=reused_from,
            output_tail=output,
            new_findings=verdict.new_findings if verdict else None,
            new_fingerprints=verdict.new_fingerprints if verdict else (),
            stale_baseline=verdict.stale_baseline if verdict else (),
            attempts=len(tried) if check.retries and tried else None,
            flaky=status == PASS and len(tried) > 1,
        )

    started = time.monotonic()
    digests: tuple[str, str] | None = None
    plugin_id = check.plugin
    recorded = record_check is not None and plugin_id is not None
    if record_check is not None and plugin_id is not None:

        def attempt() -> tuple[str, int | None, str]:
            result = record_check(plugin_id)
            status = PASS if result.verdict == "pass" else FAIL
            return status, None, json.dumps(result.output)

    elif check.command is None:
        status = AWAITING_INPUT if check.kind in INPUT_KINDS else FAIL
        return outcome(status, None, started)
    else:
        command = check.command
        files: Sequence[str] = () if edited is None else (edited,)
        if check.scope and paths is not None:
            changed = paths()
            if isinstance(changed, Unavailable):
                if check.sarif:
                    discard_report(root, check.id)
                return outcome(
                    FAIL, None, started, reason=f"changed paths unavailable: {changed.reason}"
                )
            in_scope = paths_in_scope(check.scope, changed)
            if not in_scope:
                scope = ", ".join(check.scope)
                return outcome(SKIP, None, started, reason=f"no changed path in scope: {scope}")
            files = in_scope
        narrowed = bool(files) and FILES_PLACEHOLDER in command
        if reuse is not None and paths is None:
            found = _find_reuse(root, check, revision, reuse)
            digests, original = found
            if original is not None:
                return outcome(PASS, 0, started, digests=digests, reused_from=original)
        cwd = root / check.cwd if check.cwd else root

        def expand(text: str) -> str:
            return expand_files(text, files) if files else text

        def execute(text: str) -> int:
            exits.append(runner(text, cwd=cwd, env=env, timeout=check.timeout).returncode)
            return exits[-1]

        def attempt() -> tuple[str, int | None, str]:
            if not check.sarif:
                exit_code = execute(expand(command))
                return PASS if exit_code == 0 else FAIL, exit_code, ""
            verdict = judge_sarif(
                root, check, command, expand=expand, execute=execute, partial=narrowed
            )
            verdicts.append(verdict)
            return PASS if verdict.passed else FAIL, verdict.exit_code, ""

    def judged() -> CheckOutcome:
        try:
            status, exit_code, output = attempt()
        except RunTimeout:
            return outcome(TIMEOUT, TIMEOUT_EXIT_CODE, started, timed_out=True, digests=digests)
        except Exception as error:
            failed = "record check" if plugin_id else "sarif check" if check.sarif else ""
            reason = f"{failed} failed: {type(error).__name__}: {error}" if failed else ""
            exit_code = exits[-1] if exits and check.sarif else None
            return outcome(FAIL, exit_code, started, reason=reason, digests=digests)
        return outcome(status, exit_code, started, digests=digests, output=output)

    def bounded() -> CheckOutcome:
        finished: list[CheckOutcome] = []
        worker = threading.Thread(target=lambda: finished.append(judged()), daemon=True)
        worker.start()
        worker.join(check.timeout)
        expired = worker.is_alive()
        if finished:
            return finished[0]
        if expired:
            return outcome(TIMEOUT, TIMEOUT_EXIT_CODE, started, timed_out=True)
        return outcome(FAIL, None, started, reason="record check stopped without a result")

    while True:
        tried.append(len(tried) + 1)
        exits.clear()
        verdicts.clear()
        result = bounded() if recorded else judged()
        if result.status == PASS or len(tried) > check.retries:
            return result


def _find_reuse(
    root: Path, check: CheckSpec, revision: str, reuse: Reuse
) -> tuple[tuple[str, str], str | None]:
    try:
        digests = (execution_digest(check, reuse.python), scope_digest(root, check.scope, revision))
        if not check.deterministic:
            return digests, None
        records = reuse.lookup(check.id)
    except (ToolError, StoreError, OSError, RuntimeError, ValueError) as error:
        raise ReuseLookupError(f"reuse lookup failed for {check.id}: {error}") from error
    payloads = [check_run_payload(record) for record in records]
    hit = find_reusable(payloads, check, digests[0], digests[1], reuse.signers)
    if hit is None:
        return digests, None
    return digests, next(r["id"] for r, p in zip(records, payloads, strict=True) if p is hit)


def _run_record_check(
    root: Path,
    config: ProjectConfig,
    plugin_id: str,
    revision: str,
    stage: AnalysisStage,
    phase: str | None,
    records: Sequence[Record] | None,
) -> TechniqueResult:
    if not phase:
        raise ValueError("record check needs a phase")
    if not records:
        raise ValueError("record check needs records")
    passed = stage_records(records, phase, stage)
    if current_phase(phase, passed) is None:
        raise ValueError(f"record check found no phase record for {phase}")
    factory = resolve_plugin("tuner.verify", plugin_id).load()
    if not callable(factory):
        raise ValueError(f"plugin {plugin_id} is not constructible")
    plugin = factory()
    if not isinstance(plugin, BuiltinPlugin):
        raise ValueError(f"plugin {plugin_id} has no run method")
    plugin.validate_config(config)
    context = PluginContext(
        root=root,
        stage="phase",
        revision=revision,
        phase=phase,
        analysis_stage=stage,
        phase_records=passed,
    )
    return validate_technique_result(plugin, plugin.run(config, context))


def _collect(outcome: CheckOutcome, sink: Callable[[CheckOutcome], None] | None) -> CheckOutcome:
    if sink is not None:
        sink(outcome)
    return outcome


def _git_paths(root: Path, *args: str) -> tuple[str, ...] | Unavailable:
    result = Git(root).run("diff", "--name-only", "--diff-filter=d", "--no-renames", "-z", *args)
    if result.returncode != 0:
        return Unavailable(
            f"git diff failed with code {result.returncode}: {result.stderr.strip()}"
        )
    return tuple(path for path in result.stdout.split("\0") if path)


def _path_source(
    root: Path, trigger: str, changed_paths: Sequence[str] | None, base: str | None
) -> Callable[[], Sequence[str] | Unavailable] | None:
    if trigger == COMMIT_TRIGGER:
        if changed_paths is not None:
            return lambda: tuple(changed_paths)
        return lambda: _git_paths(root, "--cached")
    if trigger in BASE_DIFF_TRIGGERS:
        if changed_paths is not None:
            return lambda: tuple(changed_paths)
        if not base:
            raise ValueError(f"{trigger} needs a base to diff against")
        return lambda: _git_paths(root, f"{base}...HEAD")
    return None


def runnable_level(root: Path, name: str) -> LevelSpec:
    config = load_project_config(root)
    level = config.levels.get(name)
    if level is None:
        raise ValueError(f"unknown level: {name}")
    if not level.checks:
        raise ValueError(f"level {name} selects no check")
    for check_id in level.checks:
        check = config.checks[check_id]
        if level.trigger in APPROVE_STAGES and check.plugin is not None:
            raise ValueError(f"level {name}: check {check_id} reads records and needs a phase")
        filled = bool(check.scope) and level.trigger in CHANGED_PATH_TRIGGERS
        if check.command is not None and FILES_PLACEHOLDER in check.command and not filled:
            raise ValueError(
                f"level {name}: check {check_id} gets no files for {FILES_PLACEHOLDER}"
            )
    return level


def run_trigger(
    root: Path,
    trigger: str,
    revision: str,
    *,
    runner: Runner | None = None,
    changed_paths: Sequence[str] | None = None,
    base: str | None,
    on_outcome: Callable[[CheckOutcome], None] | None = None,
    reuse: Reuse | None = None,
    phase: str | None = None,
    records: Sequence[Record] | None = None,
    quarantined: frozenset[str] = frozenset(),
    level: str | None = None,
) -> TriggerRun:
    config = load_project_config(root)
    if level is not None:
        config = replace(config, levels={level: config.levels[level]})
    env = dict(os.environ)
    if trigger == LAND_TRIGGER and config.ci.python:
        env["UV_PYTHON"] = config.ci.python
    run = runner if runner is not None else _shell
    source = _path_source(root, trigger, changed_paths, base)
    stage = APPROVE_STAGES.get(trigger)

    record_check = (
        None
        if stage is None
        else partial(
            _run_record_check,
            root,
            config,
            revision=revision,
            stage=stage,
            phase=phase,
            records=records,
        )
    )

    def settle(selected: SelectedCheck) -> CheckOutcome:
        return run_check(root, selected, env, run, source, reuse, revision, record_check)

    selection = select_checks(config, trigger, quarantined)
    outcomes = tuple(_collect(settle(s), on_outcome) for s in selection)
    timings: list[LevelTiming] = []
    for spec in config.levels.values():
        if spec.trigger != trigger:
            continue
        spent = sum(o.duration_s for o in outcomes if spec.name in o.levels)
        timings.append(LevelTiming(spec.name, spent, spec.budget, spent > spec.budget))
    return TriggerRun(outcomes=outcomes, levels=tuple(timings))


def run_single(root: Path, check_id: str, *, runner: Runner | None = None) -> CheckOutcome:
    config = load_project_config(root)
    check = config.checks.get(check_id)
    if check is None:
        raise ValueError(f"unknown check: {check_id}")
    env = dict(os.environ)
    if config.ci.python:
        env["UV_PYTHON"] = config.ci.python
    selected = SelectedCheck(check, DEFAULT_GATE, ())
    return run_check(root, selected, env, runner if runner is not None else _shell)
