from __future__ import annotations

import hashlib
import os
import signal
import threading
import time
from collections.abc import Callable, Collection, Generator, Mapping, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from types import FrameType
from typing import Protocol, runtime_checkable

from orchestra.canon.check_run import read_check_runs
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
from orchestra.conductor.verification.check import parse_failing_node_ids
from orchestra.conductor.verification.levels import base_run, budget
from orchestra.conductor.verification.levels.sarif_check import (
    SarifVerdict,
    discard_report,
    judge_sarif,
)
from orchestra.conductor.verification.phase_diff import Unavailable
from orchestra.tools import CliTool, Git, RunTimeout, pinned_code, pytest_output
from orchestra.tools.errors import OrchestraError, ToolError
from orchestra.tuner.catalog import SelectedCheck, expand_files, paths_in_scope, select_checks
from orchestra.tuner.catalog.scope import FILES_PLACEHOLDER
from orchestra.tuner.evidence.digests import cache_key, execution_digest, scope_digest
from orchestra.tuner.evidence.levels import TIMEOUT_EXIT_CODE, FailureOwner
from orchestra.tuner.evidence.reuse import find_reusable
from orchestra.tuner.meta.output import dump_json
from orchestra.tuner.plugins.api import BuiltinPlugin, PluginContext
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
OUTPUT_TAIL_LIMIT = 4000
_STDERR_SHARE = OUTPUT_TAIL_LIMIT // 4


_PLUGIN_STATUS = {"pass": PASS, "fail": FAIL, "skip": SKIP, "error": FAIL}


class _PluginTimeout(BaseException):
    pass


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


class ReuseLookupError(OrchestraError, RuntimeError):
    pass


@dataclass(frozen=True)
class PluginRun:
    config: ProjectConfig
    kind: str | None = None
    domain: str | None = None
    base: str | None = None
    phase: str = ""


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
    return CliTool(cwd, timeout=timeout, env=env).capture_group(["sh", "-c", command])


@contextmanager
def _deadline(seconds: int) -> Generator[None]:
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError("plugin timeout needs the main thread")

    def expire(signum: int, frame: FrameType | None) -> None:
        raise _PluginTimeout

    previous = signal.signal(signal.SIGALRM, expire)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def _plugin_context(root: Path, revision: str, invocation: PluginRun) -> PluginContext:
    context = PluginContext(
        root=root,
        stage="phase",
        revision=revision,
        kind=invocation.kind,
        domain=invocation.domain,
        phase=invocation.phase,
    )
    if invocation.base:
        context = replace(context, base_revision=invocation.base)
    if revision:
        context = replace(context, phase_head=revision)
    return context


def _run_plugin(
    root: Path, check: CheckSpec, plugin_id: str, revision: str, invocation: PluginRun
) -> TechniqueResult:
    factory = resolve_plugin("tuner.verify", plugin_id).load()
    if not callable(factory):
        raise ValueError(f"plugin {plugin_id} is not constructible")
    plugin = factory()
    if not isinstance(plugin, BuiltinPlugin):
        raise ValueError(f"plugin {plugin_id} has no run method")
    plugin.validate_config(invocation.config)
    if getattr(plugin, "requires_calibration", False) and (
        invocation.kind is None or invocation.domain is None
    ):
        raise ValueError(
            f"plugin check {check.id} needs the phase kind and domain; run it with --phase "
            "for a phase that has an effort and a blueprint"
        )
    context = _plugin_context(root, revision, invocation)
    with _deadline(check.timeout):
        return validate_technique_result(plugin, plugin.run(invocation.config, context))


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
    check = selected.check
    exits: list[int] = []
    tails: list[str] = []
    verdicts: list[SarifVerdict] = []
    tried: list[int] = []
    queue_s = 0.0
    node_ids: list[str] = []
    messages: dict[str, str] = {}
    pytest_root = root
    attribute = trigger in BASE_DIFF_TRIGGERS

    @contextmanager
    def admission() -> Generator[None]:
        nonlocal started, queue_s, env
        if check.kind != "dynamic" or edited is not None:
            yield
            return
        with budget.verification_slot(check.id, on_queue) as waited:
            queue_s = waited
            started += waited
            settings = budget.child_environment(env)
            if check.command is None:
                with budget.exported(settings):
                    yield
            else:
                env = {**env, **settings}
                yield

    def outcome(
        status: str,
        exit_code: int | None,
        started: float,
        timed_out: bool = False,
        reason: str = "",
        digests: tuple[str, str] | None = None,
        reused_from: str | None = None,
        output: str = "",
    ) -> CheckOutcome:
        verdict = verdicts[-1] if verdicts else None
        return CheckOutcome(
            check_id=check.id,
            status=status,
            gate=selected.gate,
            levels=selected.levels,
            exit_code=exit_code,
            duration_s=time.monotonic() - started,
            queue_s=queue_s,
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
            owner="code" if attribute and status in (FAIL, TIMEOUT) else None,
        )

    started = time.monotonic()
    digests: tuple[str, str] | None = None
    command = check.command
    if command is None and check.kind in INPUT_KINDS:
        return outcome(AWAITING_INPUT, None, started)

    def plugin_attempt() -> CheckOutcome:
        nonlocal pytest_root
        if check.plugin is None or plugins is None:
            return outcome(FAIL, None, started)
        try:
            technique = _run_plugin(root, check, check.plugin, revision, plugins)
        except _PluginTimeout:
            return outcome(
                TIMEOUT,
                TIMEOUT_EXIT_CODE,
                started,
                timed_out=True,
                reason=f"plugin {check.plugin} exceeded {check.timeout}s",
            )
        except Exception as error:
            reason = f"plugin {check.plugin} failed: {type(error).__name__}: {error}"
            return outcome(FAIL, None, started, reason=reason)
        summary = technique.output.get("summary")
        detail = summary if isinstance(summary, str) and summary else f"plugin {check.plugin}"
        reason = f"error: {detail}" if technique.verdict == "error" else detail
        if attribute and check.plugin == "test-impacted":
            reported_root = technique.output.get("pytest_rootdir")
            if isinstance(reported_root, str):
                pytest_root = Path(reported_root)
            reported = technique.output.get("failed_tests")
            if isinstance(reported, list):
                node_ids.extend(node for node in reported if isinstance(node, str) and "::" in node)
            output = technique.output.get("output_tail")
            if isinstance(output, str):
                messages.update(pytest_output.failure_messages(output))
                if not node_ids:
                    node_ids.extend(parse_failing_node_ids(output))
        return outcome(
            _PLUGIN_STATUS[technique.verdict],
            None,
            started,
            reason=reason,
            output=dump_json(technique.output),
        )

    files: Sequence[str] = () if edited is None else (edited,)
    if command is not None and check.scope and paths is not None:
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
    narrowed = bool(files) and command is not None and FILES_PLACEHOLDER in command
    if command is not None and reuse is not None and paths is None:
        found = _find_reuse(root, check, revision, reuse)
        digests, original = found
        if original is not None:
            return outcome(PASS, 0, started, digests=digests, reused_from=original)
    cwd = root / check.cwd if check.cwd else root

    def expand(text: str) -> str:
        return expand_files(text, files) if files else text

    def execute(text: str) -> int:
        nonlocal pytest_root
        result = runner(text, cwd=cwd, env=env, timeout=check.timeout)
        exits.append(result.returncode)
        tails.append(_captured_tail(result))
        if attribute and result.returncode != 0 and isinstance(result, _Captured):
            output = f"{result.stdout}\n{result.stderr}"
            node_ids.extend(parse_failing_node_ids(output))
            messages.update(pytest_output.failure_messages(output))
            pytest_root = pytest_output.pytest_rootdir(output, root)
        return exits[-1]

    def attempt(command: str) -> tuple[str, int | None, str]:
        if not check.sarif:
            exit_code = execute(expand(command))
            if exit_code == 0:
                return PASS, exit_code, ""
            return FAIL, exit_code, tails[-1]
        verdict = judge_sarif(
            root, check, command, expand=expand, execute=execute, partial=narrowed
        )
        verdicts.append(verdict)
        return PASS if verdict.passed else FAIL, verdict.exit_code, ""

    def judged(lease: ExitStack) -> CheckOutcome:
        try:
            if not tried:
                lease.enter_context(admission())
            tried.append(len(tried) + 1)
            if command is None:
                return plugin_attempt()
            status, exit_code, output = attempt(command)
        except RunTimeout:
            return outcome(TIMEOUT, TIMEOUT_EXIT_CODE, started, timed_out=True, digests=digests)
        except Exception as error:
            reason = f"sarif check failed: {type(error).__name__}: {error}" if check.sarif else ""
            if not tried:
                reason = f"verification admission failed: {error}"
            exit_code = exits[-1] if exits and check.sarif else None
            return outcome(FAIL, exit_code, started, reason=reason, digests=digests)
        return outcome(status, exit_code, started, digests=digests, output=output)

    def next_attempt(lease: ExitStack) -> CheckOutcome:
        nonlocal pytest_root
        pytest_root = root
        exits.clear()
        verdicts.clear()
        node_ids.clear()
        messages.clear()
        return judged(lease)

    def refresh(command: str) -> str:
        try:
            result = runner(command, cwd=cwd, env=env, timeout=check.timeout)
        except RunTimeout:
            return f"refresh {command!r} timed out after {check.timeout}s"
        except (OSError, ToolError) as error:
            return f"refresh {command!r} could not start: {error}"
        if result.returncode != 0:
            return f"refresh {command!r} exited with code {result.returncode}"
        return ""

    with ExitStack() as lease:
        first = result = next_attempt(lease)
        first_nodes = tuple(node_ids)
        first_messages = dict(messages)
        first_pytest_root = pytest_root
        while tried and result.status in (FAIL, TIMEOUT) and len(tried) <= check.retries:
            result = next_attempt(lease)
        if tried and result.status in (FAIL, TIMEOUT) and check.refresh is not None:
            failure = refresh(check.refresh)
            if failure:
                output = f"{first.output_tail}\n{failure}".lstrip("\n")
                result = replace(
                    first, output_tail=output[-OUTPUT_TAIL_LIMIT:], attempts=result.attempts
                )
                node_ids[:] = first_nodes
                messages.clear()
                messages.update(first_messages)
                pytest_root = first_pytest_root
            else:
                result = replace(next_attempt(lease), refreshed=True, flaky=False)
        if attribute and result.status in (FAIL, TIMEOUT):
            attribution = base_run.classify(
                root,
                cwd,
                pytest_root,
                plugins.base if plugins else None,
                revision,
                node_ids,
                env,
                check.timeout,
                head_messages=messages,
                node_cwd=root if check.plugin == "test-impacted" else cwd,
            )
            result = replace(
                result,
                owner=attribution.owner,
                reason="; ".join(filter(None, (result.reason, attribution.reason))),
                failing_node_ids=tuple(dict.fromkeys(node_ids)),
                replay_revision=attribution.replay_revision,
            )
        return replace(result, duration_s=time.monotonic() - started)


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


def _cache_hit(
    lookup: Callable[[str], Sequence[Record]], check_id: str, key: str, scope: str
) -> str | None:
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
            return run.id
    return None


def _collect(outcome: CheckOutcome, sink: Callable[[CheckOutcome], None] | None) -> CheckOutcome:
    if sink is not None:
        sink(outcome)
    return outcome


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
) -> TriggerRun:
    del records
    config = load_project_config(root)
    if level is not None:
        config = replace(config, levels={level: config.levels[level]})
    env = pinned_code.without_pin(os.environ)
    if trigger == LAND_TRIGGER and config.ci.python:
        env["UV_PYTHON"] = config.ci.python
    run = runner if runner is not None else _shell
    source = _path_source(root, trigger, changed_paths, base)

    invocation = PluginRun(config, kind=kind, domain=domain, base=base, phase=phase or "")

    def settle(selected: SelectedCheck) -> CheckOutcome:
        check = selected.check
        paths = source

        def execute() -> CheckOutcome:
            return run_check(
                root,
                selected,
                env,
                run,
                paths,
                reuse,
                revision,
                plugins=invocation,
                on_queue=on_queue,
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
                reused_from=original,
            )
        return replace(execute(), execution_digest=key, scope_digest=scope)

    selection = select_checks(config, trigger, quarantined)
    if only_checks is not None:
        allowed = set(only_checks)
        selection = tuple(item for item in selection if item.check.id in allowed)
    outcomes = tuple(_collect(settle(s), on_outcome) for s in selection)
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
    return run_check(
        root,
        selected,
        env,
        runner if runner is not None else _shell,
        revision=revision,
        plugins=PluginRun(config, kind=kind, domain=domain, base=base, phase=phase),
    )
