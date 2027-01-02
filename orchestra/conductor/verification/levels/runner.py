from __future__ import annotations

import hashlib
import json
import math
import os
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import Protocol, runtime_checkable

from orchestra.canon.check_run import CheckRun, read_check_runs
from orchestra.canon.errors import StoreError
from orchestra.canon.extensions import PluginCatalogError, resolve_plugin
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.conductor.verification.check import parse_failing_node_ids
from orchestra.conductor.verification.levels import base_run, budget
from orchestra.conductor.verification.levels.plugin_run import (
    PluginProcessError,
    PluginRun,
    PluginTimeout,
    invoke_conclude,
    plugin_has_runner_steps,
    run_plugin,
    run_plugin_select,
)
from orchestra.conductor.verification.levels.progress import CheckWatch
from orchestra.conductor.verification.levels.sarif_check import (
    SarifVerdict,
    discard_report,
    judge_sarif,
)
from orchestra.conductor.verification.phase_diff import Unavailable
from orchestra.conductor.verification.runners import (
    CheckRunner,
    RunnerAdmissionError,
    RunnerContext,
    RunnerEstimate,
    RunnerFault,
    choose_runner,
    run_runner,
)
from orchestra.config.project_config import (
    DEFAULT_GATE,
    CheckSpec,
    LevelSpec,
    load_project_config,
)
from orchestra.config.runner_config import (
    CheckRouting,
    CheckRunnerSpec,
    load_check_routing,
)
from orchestra.score.lookups import corrected_ids
from orchestra.tools import CliTool, Git, RunTimeout, pinned_code, pytest_output
from orchestra.tools.errors import OrchestraError, ToolError
from orchestra.tuner.catalog import SelectedCheck, expand_files, paths_in_scope, select_checks
from orchestra.tuner.catalog.scope import FILES_PLACEHOLDER
from orchestra.tuner.evidence.digests import cache_key, execution_digest, scope_digest
from orchestra.tuner.evidence.levels import TIMEOUT_EXIT_CODE, FailureOwner
from orchestra.tuner.evidence.reuse import find_reusable
from orchestra.tuner.meta.output import dump_json
from orchestra.tuner.plugins.api import EarlierResult
from orchestra.tuner.plugins.technique import TechniqueResult
from orchestra.tuner.plugins.work import RunnerReport, TestWork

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
OUTPUT_TAIL_LIMIT = 4000
_STDERR_SHARE = OUTPUT_TAIL_LIMIT // 4


_PLUGIN_STATUS = {"pass": PASS, "fail": FAIL, "skip": SKIP, "error": FAIL}


class _Completed(Protocol):
    @property
    def returncode(self) -> int: ...


@runtime_checkable
class _Captured(Protocol):
    stdout: str
    stderr: str


Runner = Callable[..., _Completed]


def _captured_tail(result: _Completed) -> str:
    if not isinstance(result, _Captured):
        return ""
    errors = result.stderr[-_STDERR_SHARE:]
    return result.stdout[-(OUTPUT_TAIL_LIMIT - len(errors)) :] + errors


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
    queue_s: float = 0.0
    refreshed: bool = False
    owner: FailureOwner | None = None
    failing_node_ids: tuple[str, ...] = ()
    replay_revision: str | None = None
    runner: str | None = None
    predicted_queue_s: float | None = None
    predicted_run_s: float | None = None
    run_s: float | None = None


class ReuseLookupError(OrchestraError, RuntimeError):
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


def _uses_check_runner(check: CheckSpec) -> bool:
    return check.plugin is not None and plugin_has_runner_steps(check.plugin)


def _shell(
    command: str,
    *,
    cwd: Path,
    env: Mapping[str, str],
    timeout: int,
    mirror: Path | None = None,
) -> _Completed:
    # A Python child holds its output in a buffer when stdout is not a terminal.
    live = env if mirror is None else {**env, "PYTHONUNBUFFERED": "1"}
    return CliTool(cwd, timeout=timeout, env=live).capture_group(
        ["sh", "-c", command], mirror=mirror
    )


@dataclass
class _RouteEntry:
    runner: str
    predicted_queue_s: float | None = None
    predicted_run_s: float | None = None
    reason: str = ""
    fault: str = ""
    address: str | None = None

    def to_json(self) -> JsonObject:
        value: JsonObject = {"runner": self.runner}
        if self.predicted_queue_s is not None and self.predicted_run_s is not None:
            value["predicted_queue_s"] = self.predicted_queue_s
            value["predicted_run_s"] = self.predicted_run_s
        if self.reason:
            value["reason"] = self.reason
        if self.fault:
            value["fault"] = self.fault
        if self.address:
            value["address"] = self.address
        return value


@dataclass
class _AttemptState:
    pytest_root: Path
    exits: list[int]
    tails: list[str]
    verdicts: list[SarifVerdict]
    node_ids: list[str]
    messages: dict[str, str]
    runner: str | None = None
    predicted_queue_s: float | None = None
    predicted_run_s: float | None = None
    run_s: float | None = None
    routing: list[_RouteEntry] = field(default_factory=list)

    @classmethod
    def fresh(cls, root: Path) -> _AttemptState:
        return cls(
            pytest_root=root,
            exits=[],
            tails=[],
            verdicts=[],
            node_ids=[],
            messages={},
        )


def _valid_seconds(value: float) -> bool:
    return math.isfinite(value) and value >= 0


def _estimate_times(estimate: RunnerEstimate) -> tuple[float, float] | None:
    if estimate.reason:
        return None
    queue, run = estimate.queue_s, estimate.run_s
    if queue is None or run is None:
        return None
    if not _valid_seconds(queue) or not _valid_seconds(run):
        return None
    return float(queue), float(run)


def _load_runner(spec: CheckRunnerSpec) -> CheckRunner:
    try:
        registration = resolve_plugin(
            "conductor.check_runner",
            spec.adapter,
            key=f"verification.runners.{spec.name}.adapter",
        )
    except PluginCatalogError as exc:
        raise RunnerFault(spec.name, exc) from exc
    try:
        factory = registration.load()
    except (ImportError, AttributeError) as error:
        raise RunnerFault(spec.name, error) from error
    if not callable(factory):
        raise RunnerFault(spec.name, f"adapter {spec.adapter!r} is not constructible")
    adapter = factory()
    if not isinstance(adapter, CheckRunner):
        raise RunnerFault(
            spec.name,
            f"adapter {spec.adapter!r} has no estimate, start, poll, collect or cancel method",
        )
    return adapter


class _CheckExecution:
    def __init__(
        self,
        *,
        root: Path,
        selected: SelectedCheck,
        env: Mapping[str, str],
        runner: Runner,
        paths: Callable[[], Sequence[str] | Unavailable] | None,
        reuse: Reuse | None,
        revision: str,
        edited: str | None,
        plugins: PluginRun | None,
        on_queue: budget.QueueCallback | None,
        trigger: str,
    ) -> None:
        self.root = root
        self.selected = selected
        self.check = selected.check
        self.env = env
        self.runner = runner
        self.paths = paths
        self.reuse = reuse
        self.revision = revision
        self.edited = edited
        self.plugins = plugins
        self.on_queue = on_queue
        self.attribute = trigger in BASE_DIFF_TRIGGERS
        self.started = time.monotonic()
        self.queue_s = 0.0
        self.tried: list[int] = []
        self.digests: tuple[str, str] | None = None
        self.files: Sequence[str] = () if edited is None else (edited,)
        self.narrowed = False
        self.cwd = root / self.check.cwd if self.check.cwd else root
        self._attempt = _AttemptState.fresh(root)
        self._lease: ExitStack | None = None
        self._admitted = False
        self._runner_steps: bool | None = None
        self._attempt_predicted_run_s: float | None = None
        self._pinned_runner: str | None = None

    def _ensure_admission(self, predicted_s: float | None = None) -> None:
        if self._admitted:
            return
        if self.check.kind != "dynamic" or self.edited is not None:
            self._admitted = True
            return
        if self._lease is None:
            raise RuntimeError("verification admission needs an active check lease")
        waited = self._lease.enter_context(
            budget.verification_slot(self.check.id, self.on_queue, predicted_s=predicted_s)
        )
        self._admitted = True
        self.queue_s = waited
        self.started += waited
        settings = budget.child_environment(self.env)
        self.env = {**self.env, **settings}
        if self.check.command is None:
            self._lease.enter_context(budget.exported(settings))

    def _outcome(
        self,
        status: str,
        exit_code: int | None,
        *,
        timed_out: bool = False,
        reason: str = "",
        digests: tuple[str, str] | None = None,
        reused_from: str | None = None,
        output: str = "",
    ) -> CheckOutcome:
        verdict = self._attempt.verdicts[-1] if self._attempt.verdicts else None
        return CheckOutcome(
            check_id=self.check.id,
            status=status,
            gate=self.selected.gate,
            levels=self.selected.levels,
            exit_code=exit_code,
            duration_s=time.monotonic() - self.started,
            queue_s=self.queue_s,
            timed_out=timed_out,
            reason=verdict.reason if verdict else reason,
            execution_digest=digests[0] if digests else None,
            scope_digest=digests[1] if digests else None,
            reused_from=reused_from,
            output_tail=output,
            new_findings=verdict.new_findings if verdict else None,
            new_fingerprints=verdict.new_fingerprints if verdict else (),
            stale_baseline=verdict.stale_baseline if verdict else (),
            attempts=len(self.tried) if self.check.retries and self.tried else None,
            flaky=status == PASS and len(self.tried) > 1,
            owner="code" if self.attribute and status in (FAIL, TIMEOUT) else None,
            runner=self._attempt.runner,
            predicted_queue_s=self._attempt.predicted_queue_s,
            predicted_run_s=self._attempt.predicted_run_s,
            run_s=self._attempt.run_s,
        )

    def _resolve_scope(self) -> CheckOutcome | None:
        if self.check.command is None or not self.check.scope or self.paths is None:
            return None
        changed = self.paths()
        if isinstance(changed, Unavailable):
            if self.check.sarif:
                discard_report(self.root, self.check.id)
            return self._outcome(FAIL, None, reason=f"changed paths unavailable: {changed.reason}")
        in_scope = paths_in_scope(self.check.scope, changed)
        if not in_scope:
            scope = ", ".join(self.check.scope)
            return self._outcome(SKIP, None, reason=f"no changed path in scope: {scope}")
        self.files = in_scope
        return None

    def _check_reuse(self) -> CheckOutcome | None:
        if self.check.command is None or self.reuse is None or self.paths is not None:
            return None
        digests, original = _find_reuse(self.root, self.check, self.revision, self.reuse)
        self.digests = digests
        if original is not None:
            return self._outcome(PASS, 0, digests=digests, reused_from=original)
        return None

    def _plugin_uses_runner(self) -> bool:
        if self._runner_steps is None:
            self._runner_steps = bool(
                self.check.plugin and plugin_has_runner_steps(self.check.plugin)
            )
        return self._runner_steps

    def _routed_check(self) -> bool:
        return self.check.command is None and self._plugin_uses_runner()

    def _routing(self) -> CheckRouting:
        if self.plugins is not None and self.plugins.routing is not None:
            return self.plugins.routing
        primary = Git(self.root).find_primary_checkout() or self.root
        return load_check_routing(self.root, primary)

    def _plugin_attempt(self) -> CheckOutcome:
        if self.check.plugin is None or self.plugins is None:
            return self._outcome(FAIL, None)
        try:
            technique = run_plugin(
                self.root, self.check, self.check.plugin, self.revision, self.plugins
            )
        except PluginTimeout:
            return self._outcome(
                TIMEOUT,
                TIMEOUT_EXIT_CODE,
                timed_out=True,
                reason=f"plugin {self.check.plugin} exceeded {self.check.timeout}s",
            )
        except Exception as error:  # noqa: BLE001 -- recorded as a failed check
            cause = (
                str(error)
                if isinstance(error, PluginProcessError)
                else f"{type(error).__name__}: {error}"
            )
            reason = f"plugin {self.check.plugin} failed: {cause}"
            return self._outcome(FAIL, None, reason=reason)
        return self._technique_outcome(technique)

    def _technique_outcome(self, technique: TechniqueResult) -> CheckOutcome:
        plugin_id = self.check.plugin or ""
        summary = technique.output.get("summary")
        detail = summary if isinstance(summary, str) and summary else f"plugin {plugin_id}"
        reason = f"error: {detail}" if technique.verdict == "error" else detail
        if self.attribute and plugin_id == "test-impacted":
            self._record_impacted_failures(technique.output)
        return self._outcome(
            _PLUGIN_STATUS[technique.verdict],
            None,
            reason=reason,
            output=dump_json(technique.output),
        )

    def _split_plugin_attempt(self) -> CheckOutcome:
        if self.check.plugin is None or self.plugins is None:
            return self._outcome(FAIL, None)
        plugins = self.plugins
        plugin_id = self.check.plugin
        try:
            routing = self._routing()
        except Exception as error:  # noqa: BLE001 -- recorded as a failed check
            cause = f"{type(error).__name__}: {error}"
            return self._outcome(FAIL, None, reason=f"plugin {plugin_id} failed: {cause}")
        self._attempt.runner = routing.pool[0]
        self._attempt_predicted_run_s = None
        selection_started = time.monotonic()
        try:
            work = run_plugin_select(
                self.root,
                self.check,
                plugin_id,
                self.revision,
                plugins,
                self.check.timeout,
            )
        except PluginTimeout:
            return self._outcome(
                TIMEOUT,
                TIMEOUT_EXIT_CODE,
                timed_out=True,
                reason=f"plugin {plugin_id} exceeded {self.check.timeout}s",
            )
        except Exception as error:  # noqa: BLE001 -- recorded as a failed check
            cause = (
                str(error)
                if isinstance(error, PluginProcessError)
                else f"{type(error).__name__}: {error}"
            )
            return self._outcome(FAIL, None, reason=f"plugin {plugin_id} failed: {cause}")
        selection_elapsed = time.monotonic() - selection_started
        remaining = max(0.0, self.check.timeout - selection_elapsed)
        if not work.groups:
            try:
                technique = invoke_conclude(
                    self.root,
                    self.check,
                    plugin_id,
                    self.revision,
                    plugins,
                    work,
                    RunnerReport(),
                )
            except Exception as error:  # noqa: BLE001 -- recorded as a failed check
                cause = f"{type(error).__name__}: {error}"
                return self._outcome(FAIL, None, reason=f"plugin {plugin_id} failed: {cause}")
            return self._technique_outcome(technique)
        try:
            settings = budget.child_environment(self.env)
        except Exception as error:  # noqa: BLE001 -- recorded as a failed check
            return self._outcome(
                FAIL,
                None,
                reason=f"verification admission failed: {error}",
            )
        child_env = {**self.env, **settings}
        workers = int(settings[budget.WORKERS])
        times_path = Path(work.times_path) if work.times_path is not None else None
        return self._routed_attempt(
            routing,
            plugin_id,
            work,
            remaining,
            plugins=plugins,
            child_env=child_env,
            workers=workers,
            times_path=times_path,
        )

    def _routed_attempt(
        self,
        routing: CheckRouting,
        plugin_id: str,
        work: TestWork,
        remaining: float,
        *,
        plugins: PluginRun,
        child_env: Mapping[str, str],
        workers: int,
        times_path: Path | None,
    ) -> CheckOutcome:
        pool = (self._pinned_runner,) if self._pinned_runner is not None else routing.pool
        excluded: set[str] = set()
        faults: dict[str, RunnerFault] = {}
        attempt_started = time.monotonic()
        queue_at_start = self.queue_s
        budget_s = remaining
        while True:
            candidates = [name for name in pool if name not in excluded]
            if not candidates:
                break
            queued = max(0.0, self.queue_s - queue_at_start)
            active = max(0.0, time.monotonic() - attempt_started - queued)
            budget_s = max(0.0, remaining - active)
            if budget_s <= 0:
                return self._outcome(
                    TIMEOUT,
                    TIMEOUT_EXIT_CODE,
                    timed_out=True,
                    reason=f"plugin {plugin_id} exceeded {self.check.timeout}s",
                    output=self._routing_output(),
                )
            estimates: dict[str, RunnerEstimate] = {}
            adapters: dict[str, CheckRunner] = {}
            contexts: dict[str, RunnerContext] = {}
            estimate_faulted = False
            for name in candidates:
                spec = routing.runners[name]
                entry = self._route_entry(name)
                try:
                    adapter = _load_runner(spec)
                except RunnerFault as fault:
                    self._record_fault(entry, fault)
                    excluded.add(name)
                    faults[name] = fault
                    estimate_faulted = True
                    break
                context = RunnerContext(
                    root=self.root,
                    work=work,
                    config=dict(spec.config),
                    env=child_env,
                    workers=workers,
                    live_output=plugins.live_output,
                    times_path=times_path,
                    timeout_s=budget_s,
                )
                try:
                    estimate = adapter.estimate(context)
                except Exception as error:  # noqa: BLE001 -- recorded as a runner fault
                    fault = RunnerFault(name, error)
                    self._record_fault(entry, fault)
                    excluded.add(name)
                    faults[name] = fault
                    estimate_faulted = True
                    break
                if not estimate.reason and _estimate_times(estimate) is None:
                    fault = RunnerFault(name, "estimate is incomplete")
                    self._record_fault(entry, fault)
                    excluded.add(name)
                    faults[name] = fault
                    estimate_faulted = True
                    break
                self._record_estimate(entry, estimate)
                estimates[name] = estimate
                adapters[name] = adapter
                contexts[name] = context
            if estimate_faulted:
                continue
            chosen = choose_runner(
                candidates,
                estimates,
                policy=routing.policy,
                prefer_remote_within_s=routing.prefer_remote_within_s,
            )
            entry = self._route_entry(chosen)
            estimate = estimates[chosen]
            times = _estimate_times(estimate)
            estimate_reason = "" if times is not None else estimate.reason
            self._attempt.runner = chosen
            if times is not None:
                self._attempt.predicted_queue_s = times[0]
                self._attempt.predicted_run_s = times[1]
                self._attempt_predicted_run_s = times[1]
            else:
                self._attempt.predicted_queue_s = None
                self._attempt.predicted_run_s = None
                self._attempt_predicted_run_s = None
            queued = max(0.0, self.queue_s - queue_at_start)
            active = max(0.0, time.monotonic() - attempt_started - queued)
            budget_s = max(0.0, remaining - active)
            if budget_s <= 0:
                return self._outcome(
                    TIMEOUT,
                    TIMEOUT_EXIT_CODE,
                    timed_out=True,
                    reason=f"plugin {plugin_id} exceeded {self.check.timeout}s",
                    output=self._routing_output(estimate_reason=estimate_reason),
                )
            context = replace(contexts[chosen], timeout_s=budget_s)

            def admit() -> None:
                try:
                    self._ensure_admission(predicted_s=self._attempt_predicted_run_s)
                except RunnerAdmissionError:
                    raise
                except Exception as error:
                    raise RunnerAdmissionError(str(error)) from error

            try:
                driven = run_runner(
                    adapters[chosen],
                    context,
                    admit,
                    runner_name=chosen,
                    timeout_s=budget_s,
                    queue_s=lambda: self.queue_s,
                )
            except RunnerAdmissionError as error:
                return self._outcome(
                    FAIL,
                    None,
                    reason=f"verification admission failed: {error}",
                    output=self._routing_output(estimate_reason=estimate_reason),
                )
            except RunnerFault as fault:
                self._record_fault(entry, fault)
                excluded.add(chosen)
                faults[chosen] = fault
                continue
            self._attempt.run_s = driven.run_s
            if driven.report is not None and driven.report.address:
                entry.address = driven.report.address
            if driven.timed_out or driven.report is None:
                return self._outcome(
                    TIMEOUT,
                    TIMEOUT_EXIT_CODE,
                    timed_out=True,
                    reason=f"plugin {plugin_id} exceeded {self.check.timeout}s",
                    output=self._routing_output(estimate_reason=estimate_reason),
                )
            self._pinned_runner = chosen
            try:
                technique = invoke_conclude(
                    self.root,
                    self.check,
                    plugin_id,
                    self.revision,
                    plugins,
                    work,
                    driven.report,
                )
            except Exception as error:  # noqa: BLE001 -- recorded as a failed check
                cause = f"{type(error).__name__}: {error}"
                return self._outcome(
                    FAIL,
                    None,
                    reason=f"plugin {plugin_id} failed: {cause}",
                    output=self._routing_output(estimate_reason=estimate_reason),
                )
            output = dict(technique.output)
            if driven.report.warnings:
                output["warnings"] = list(driven.report.warnings)
            if self._attempt.routing:
                output["routing"] = [item.to_json() for item in self._attempt.routing]
            if estimate_reason:
                output["estimate_error"] = estimate_reason
            technique = TechniqueResult(technique.verdict, output)
            return self._technique_outcome(technique)
        reason = "; ".join(str(faults[name]) for name in pool if name in faults)
        return self._outcome(FAIL, None, reason=reason, output=self._routing_output())

    def _route_entry(self, runner: str) -> _RouteEntry:
        for entry in self._attempt.routing:
            if entry.runner == runner:
                return entry
        entry = _RouteEntry(runner)
        self._attempt.routing.append(entry)
        return entry

    def _record_fault(self, entry: _RouteEntry, fault: RunnerFault) -> None:
        entry.fault = fault.cause_text

    def _record_estimate(self, entry: _RouteEntry, estimate: RunnerEstimate) -> None:
        entry.fault = ""
        times = _estimate_times(estimate)
        if times is None:
            entry.predicted_queue_s = None
            entry.predicted_run_s = None
            entry.reason = estimate.reason
            return
        entry.predicted_queue_s = times[0]
        entry.predicted_run_s = times[1]
        entry.reason = ""

    def _routing_output(
        self, *, estimate_reason: str = "", output: JsonObject | None = None
    ) -> str:
        document: JsonObject = {} if output is None else dict(output)
        if self._attempt.routing:
            document["routing"] = [item.to_json() for item in self._attempt.routing]
        if estimate_reason:
            document["estimate_error"] = estimate_reason
        return dump_json(document) if document else ""

    def _record_impacted_failures(self, technique_output: JsonObject) -> None:
        reported_root = technique_output.get("pytest_rootdir")
        if isinstance(reported_root, str):
            self._attempt.pytest_root = Path(reported_root)
        reported = technique_output.get("failed_tests")
        if isinstance(reported, list):
            self._attempt.node_ids.extend(
                node for node in reported if isinstance(node, str) and "::" in node
            )
        output = technique_output.get("output_tail")
        if isinstance(output, str):
            self._attempt.messages.update(pytest_output.failure_messages(output))
            if not self._attempt.node_ids:
                self._attempt.node_ids.extend(parse_failing_node_ids(output))

    def _expand(self, text: str) -> str:
        return expand_files(text, self.files) if self.files else text

    def _execute(self, text: str) -> int:
        result = self.runner(text, cwd=self.cwd, env=self.env, timeout=self.check.timeout)
        self._attempt.exits.append(result.returncode)
        self._attempt.tails.append(_captured_tail(result))
        if self.attribute and result.returncode != 0 and isinstance(result, _Captured):
            output = f"{result.stdout}\n{result.stderr}"
            self._attempt.node_ids.extend(parse_failing_node_ids(output))
            self._attempt.messages.update(pytest_output.failure_messages(output))
            self._attempt.pytest_root = pytest_output.pytest_rootdir(output, self.root)
        return self._attempt.exits[-1]

    def _command_attempt(self, command: str) -> tuple[str, int | None, str]:
        if not self.check.sarif:
            exit_code = self._execute(self._expand(command))
            if exit_code == 0:
                return PASS, exit_code, ""
            return FAIL, exit_code, self._attempt.tails[-1]
        verdict = judge_sarif(
            self.root,
            self.check,
            command,
            expand=self._expand,
            execute=self._execute,
            partial=self.narrowed,
        )
        self._attempt.verdicts.append(verdict)
        return PASS if verdict.passed else FAIL, verdict.exit_code, ""

    def _judged(self, lease: ExitStack) -> CheckOutcome:
        del lease
        try:
            split = self._routed_check()
            if not self.tried and not split:
                self._ensure_admission()
            self.tried.append(len(self.tried) + 1)
            if self.check.command is None:
                if split:
                    return self._split_plugin_attempt()
                return self._plugin_attempt()
            status, exit_code, output = self._command_attempt(self.check.command)
        except RunTimeout:
            return self._outcome(TIMEOUT, TIMEOUT_EXIT_CODE, timed_out=True, digests=self.digests)
        except Exception as error:  # noqa: BLE001 -- recorded as a failed check
            reason = (
                f"sarif check failed: {type(error).__name__}: {error}" if self.check.sarif else ""
            )
            if not self.tried:
                reason = f"verification admission failed: {error}"
            exit_code = (
                self._attempt.exits[-1] if self._attempt.exits and self.check.sarif else None
            )
            return self._outcome(FAIL, exit_code, reason=reason, digests=self.digests)
        return self._outcome(status, exit_code, digests=self.digests, output=output)

    def _next_attempt(self, lease: ExitStack) -> CheckOutcome:
        self._attempt = _AttemptState.fresh(self.root)
        return self._judged(lease)

    def _refresh(self, command: str) -> str:
        try:
            result = self.runner(command, cwd=self.cwd, env=self.env, timeout=self.check.timeout)
        except RunTimeout:
            return f"refresh {command!r} timed out after {self.check.timeout}s"
        except (OSError, ToolError) as error:
            return f"refresh {command!r} could not start: {error}"
        if result.returncode != 0:
            return f"refresh {command!r} exited with code {result.returncode}"
        return ""

    def _attribute_failure(self, result: CheckOutcome) -> CheckOutcome:
        if self._attempt.node_ids:
            try:
                self._ensure_admission(predicted_s=self._attempt_predicted_run_s)
            except Exception as error:  # noqa: BLE001 -- recorded as a failed check
                reason = "; ".join(
                    filter(None, (result.reason, f"verification admission failed: {error}"))
                )
                return replace(
                    result,
                    owner="code",
                    reason=reason,
                    failing_node_ids=tuple(dict.fromkeys(self._attempt.node_ids)),
                )
        attribution = base_run.classify(
            self.root,
            self.cwd,
            self._attempt.pytest_root,
            self.plugins.base if self.plugins else None,
            self.revision,
            self._attempt.node_ids,
            self.env,
            self.check.timeout,
            head_messages=self._attempt.messages,
            node_cwd=self.root if self.check.plugin == "test-impacted" else self.cwd,
        )
        return replace(
            result,
            owner=attribution.owner,
            reason="; ".join(filter(None, (result.reason, attribution.reason))),
            failing_node_ids=tuple(dict.fromkeys(self._attempt.node_ids)),
            replay_revision=attribution.replay_revision,
        )

    def run(self) -> CheckOutcome:
        if self.check.command is None and self.check.kind in INPUT_KINDS:
            return self._outcome(AWAITING_INPUT, None)
        if (scoped := self._resolve_scope()) is not None:
            return scoped
        self.narrowed = (
            bool(self.files)
            and self.check.command is not None
            and FILES_PLACEHOLDER in self.check.command
        )
        if (reused := self._check_reuse()) is not None:
            return reused

        with ExitStack() as lease:
            self._lease = lease
            try:
                first = result = self._next_attempt(lease)
                first_attempt = self._attempt
                recoverable = (FAIL,) if self._routed_check() else (FAIL, TIMEOUT)
                while (
                    self.tried
                    and result.status in recoverable
                    and len(self.tried) <= self.check.retries
                ):
                    result = self._next_attempt(lease)
                if self.tried and result.status in recoverable and self.check.refresh is not None:
                    failure = self._refresh(self.check.refresh)
                    if failure:
                        output = f"{first.output_tail}\n{failure}".lstrip("\n")
                        result = replace(
                            first,
                            output_tail=output[-OUTPUT_TAIL_LIMIT:],
                            attempts=result.attempts,
                        )
                        self._attempt = first_attempt
                    else:
                        result = replace(self._next_attempt(lease), refreshed=True, flaky=False)
                if self.attribute and result.status in (FAIL, TIMEOUT):
                    result = self._attribute_failure(result)
                return replace(result, duration_s=time.monotonic() - self.started)
            finally:
                self._lease = None


def run_check(
    root: Path,
    selected: SelectedCheck,
    env: Mapping[str, str],
    runner: Runner,
    paths: Callable[[], Sequence[str] | Unavailable] | None = None,
    reuse: Reuse | None = None,
    revision: str = "",
    edited: str | None = None,
    plugins: PluginRun | None = None,
    on_queue: budget.QueueCallback | None = None,
    *,
    trigger: str = "",
) -> CheckOutcome:
    return _CheckExecution(
        root=root,
        selected=selected,
        env=env,
        runner=runner,
        paths=paths,
        reuse=reuse,
        revision=revision,
        edited=edited,
        plugins=plugins,
        on_queue=on_queue,
        trigger=trigger,
    ).run()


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
    hit = find_reusable(read_check_runs(records), check, digests[0], digests[1], reuse.signers)
    return digests, None if hit is None else hit.id


def _earlier_result(
    root: Path, lookup: Callable[[str], Sequence[Record]], check_id: str, revision: str
) -> EarlierResult | None:
    """The latest phase-verify result of a check at a revision that `revision` descends from."""
    git = Git(root)
    try:
        records = lookup(check_id)
        corrected = corrected_ids(records, snapshot=False)
        for run in reversed(read_check_runs(records)):
            if run.id in corrected or run.trigger != "phase-verify":
                continue
            earlier = git.resolve(run.revision)
            if earlier is None or not git.is_ancestor(earlier, revision):
                continue
            body = (run.record.get("body") or "").strip()
            whole = body.startswith("{") and body.endswith("}")
            output: JsonValue = json.loads(body) if whole else None
            return EarlierResult(run.id, earlier, output if isinstance(output, dict) else {})
    except (ToolError, StoreError, OSError, ValueError) as error:
        raise ReuseLookupError(f"earlier result lookup failed for {check_id}: {error}") from error
    return None


def _cache_hit(
    lookup: Callable[[str], Sequence[Record]], check_id: str, key: str, scope: str
) -> CheckRun | None:
    try:
        runs = read_check_runs(lookup(check_id))
    except (StoreError, OSError, ValueError) as error:
        raise ReuseLookupError(f"cache lookup failed for {check_id}: {error}") from error
    for run in reversed(runs):
        if (
            run.result == "pass"
            and run.flaky is not True
            and run.execution_digest == key
            and run.scope_digest == scope
        ):
            return run
    return None


def _collect(outcome: CheckOutcome, sink: Callable[[CheckOutcome], None] | None) -> CheckOutcome:
    if sink is not None:
        sink(outcome)
    return outcome


def _watched(
    selection: Sequence[SelectedCheck],
    settle: Callable[[SelectedCheck], CheckOutcome],
    sink: Callable[[CheckOutcome], None] | None,
    watch: CheckWatch,
) -> tuple[CheckOutcome, ...]:
    outcomes: list[CheckOutcome] = []
    watch.planned(tuple(item.check.id for item in selection))
    try:
        for item in selection:
            watch.started(item.check.id)
            outcome = _collect(settle(item), sink)
            watch.finished(
                outcome.check_id,
                outcome.status,
                seconds=outcome.duration_s,
                queued_s=outcome.queue_s,
                reason=outcome.reason,
                reused=outcome.reused_from is not None,
                output=outcome.output_tail,
            )
            outcomes.append(outcome)
    except BaseException:
        watch.close("interrupted")
        raise
    watch.close("finished")
    return tuple(outcomes)


def git_paths(root: Path, *args: str) -> tuple[str, ...] | Unavailable:
    result = Git(root).run("diff", "--name-only", "--no-renames", "-z", *args)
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
        return lambda: git_paths(root, "--cached")
    if trigger in BASE_DIFF_TRIGGERS:
        if changed_paths is not None:
            return lambda: tuple(changed_paths)
        if not base:
            raise ValueError(f"{trigger} needs a base to diff against")
        return lambda: git_paths(root, f"{base}...HEAD")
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
    on_queue: budget.QueueCallback | None = None,
    reuse: Reuse | None = None,
    phase: str | None = None,
    records: Sequence[Record] | None = None,
    quarantined: frozenset[str] = frozenset(),
    level: str | None = None,
    only_checks: Collection[str] | None = None,
    kind: str | None = None,
    domain: str | None = None,
    cache_lookup: Callable[[str], Sequence[Record]] | None = None,
    watch: CheckWatch | None = None,
) -> TriggerRun:
    del records
    config = load_project_config(root)
    if level is not None:
        verification = replace(config.verification, full_suite=None)
        config = replace(config, levels={level: config.levels[level]}, verification=verification)
    env = pinned_code.without_pin(os.environ)
    if trigger == LAND_TRIGGER and config.ci.python:
        env["UV_PYTHON"] = config.ci.python
    source = _path_source(root, trigger, changed_paths, base)

    def queued(name: str | None) -> None:
        if watch is not None:
            watch.queued(name)
        if on_queue is not None:
            on_queue(name)
        elif name is not None:
            budget.announce_queue(name)

    def settle(selected: SelectedCheck) -> CheckOutcome:
        check = selected.check
        paths = source
        mirror = None if watch is None else watch.output(check.id)
        run = runner if runner is not None else partial(_shell, mirror=mirror)

        def execute() -> CheckOutcome:
            invoked = replace(invocation, live_output=mirror)
            if (
                check.plugin == "test-impacted"
                and trigger == "phase-verify"
                and cache_lookup is not None
                and revision
            ):
                earlier = _earlier_result(root, cache_lookup, check.id, revision)
                invoked = replace(invoked, earlier=earlier)
            return run_check(
                root,
                selected,
                env,
                run,
                paths,
                reuse,
                revision,
                plugins=invoked,
                on_queue=queued,
                trigger=trigger,
            )

        if cache_lookup is None or not (check.cache and trigger in BASE_DIFF_TRIGGERS):
            return execute()
        files: tuple[str, ...] = ()
        if check.command is not None and check.scope and source is not None:
            changed = source()

            def scoped_paths() -> Sequence[str] | Unavailable:
                return changed

            paths = scoped_paths
            if isinstance(changed, Unavailable):
                return execute()
            in_scope = paths_in_scope(check.scope, changed)
            if not in_scope:
                return execute()
            if FILES_PLACEHOLDER in check.command:
                files = tuple(in_scope)
        if not revision:
            return execute()
        key = cache_key(root, check, revision, base=base)
        if key is None:
            return execute()
        scope = hashlib.sha256("\0".join(files).encode()).hexdigest() if files else key
        started = time.monotonic()
        original = _cache_hit(cache_lookup, check.id, key, scope)
        if original is not None:
            return CheckOutcome(
                check_id=check.id,
                status=PASS,
                gate=selected.gate,
                levels=selected.levels,
                exit_code=0,
                duration_s=time.monotonic() - started,
                execution_digest=key,
                scope_digest=scope,
                reused_from=original.id,
                output_tail=(original.record.get("body") or "")
                if check.plugin == "test-impacted"
                else "",
            )
        return replace(execute(), execution_digest=key, scope_digest=scope)

    selection = select_checks(config, trigger, quarantined)
    if only_checks is not None:
        allowed = set(only_checks)
        selection = tuple(item for item in selection if item.check.id in allowed)
    routing = None
    if any(_uses_check_runner(item.check) for item in selection):
        primary = Git(root).find_primary_checkout() or root
        routing = load_check_routing(root, primary)
    invocation = PluginRun(
        config, kind=kind, domain=domain, base=base, phase=phase or "", routing=routing
    )
    if watch is None:
        outcomes = tuple(_collect(settle(s), on_outcome) for s in selection)
    else:
        outcomes = _watched(selection, settle, on_outcome, watch)
    timings: list[LevelTiming] = []
    for spec in config.levels.values():
        if spec.trigger != trigger:
            continue
        spent = sum(o.duration_s for o in outcomes if spec.name in o.levels)
        timings.append(LevelTiming(spec.name, spent, spec.budget, spent > spec.budget))
    return TriggerRun(outcomes=outcomes, levels=tuple(timings))


def run_single(
    root: Path,
    check_id: str,
    *,
    runner: Runner | None = None,
    revision: str = "",
    base: str | None = None,
    phase: str = "",
    kind: str | None = None,
    domain: str | None = None,
) -> CheckOutcome:
    config = load_project_config(root)
    check = config.checks.get(check_id)
    if check is None:
        raise ValueError(f"unknown check: {check_id}")
    env = pinned_code.without_pin(os.environ)
    if config.ci.python:
        env["UV_PYTHON"] = config.ci.python
    selected = SelectedCheck(check, DEFAULT_GATE, ())
    routing = None
    if _uses_check_runner(check):
        primary = Git(root).find_primary_checkout() or root
        routing = load_check_routing(root, primary)
    return run_check(
        root,
        selected,
        env,
        runner if runner is not None else _shell,
        revision=revision,
        plugins=PluginRun(
            config, kind=kind, domain=domain, base=base, phase=phase, routing=routing
        ),
    )
