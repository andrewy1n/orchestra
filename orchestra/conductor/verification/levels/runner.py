from __future__ import annotations

import os
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Protocol

from orchestra.canon.errors import StoreError
from orchestra.canon.project_config import CheckSpec, load_project_config
from orchestra.canon.types import Record
from orchestra.tools import Git, RunTimeout, run_subprocess
from orchestra.tools.errors import ToolError
from orchestra.tuner.catalog import SelectedCheck, expand_files, paths_in_scope, select_checks
from orchestra.tuner.evidence.digests import execution_digest, scope_digest
from orchestra.tuner.evidence.levels import TIMEOUT_EXIT_CODE
from orchestra.tuner.evidence.record_facts import check_run_payload
from orchestra.tuner.evidence.reuse import find_reusable

PASS = "pass"
FAIL = "fail"
TIMEOUT = "timeout"
AWAITING_INPUT = "awaiting-input"
SKIP = "skip"
LAND_TRIGGER = "land"
COMMIT_TRIGGER = "commit"
BASE_DIFF_TRIGGERS = frozenset({"task-close", "phase-verify"})
INPUT_KINDS = frozenset({"human", "review"})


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
) -> CheckOutcome:
    check = selected.check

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
        return CheckOutcome(
            check_id=check.id,
            status=status,
            gate=selected.gate,
            levels=selected.levels,
            exit_code=exit_code,
            duration_s=time.monotonic() - started,
            timed_out=timed_out,
            reason=reason,
            execution_digest=digests[0] if digests else None,
            scope_digest=digests[1] if digests else None,
            reused_from=reused_from,
            output_tail=output,
        )

    started = time.monotonic()
    digests: tuple[str, str] | None = None
    if check.command is None:
        status = AWAITING_INPUT if check.kind in INPUT_KINDS else FAIL
        return outcome(status, None, started)
    command = check.command
    if check.scope and paths is not None:
        changed = paths()
        if isinstance(changed, Unavailable):
            return outcome(
                FAIL, None, started, reason=f"changed paths unavailable: {changed.reason}"
            )
        in_scope = paths_in_scope(check.scope, changed)
        if not in_scope:
            scope = ", ".join(check.scope)
            return outcome(SKIP, None, started, reason=f"no changed path in scope: {scope}")
        command = expand_files(command, in_scope)
    if reuse is not None and paths is None:
        found = _find_reuse(root, check, revision, reuse)
        digests, original = found
        if original is not None:
            return outcome(PASS, 0, started, digests=digests, reused_from=original)
    cwd = root / check.cwd if check.cwd else root

    try:
        completed = runner(command, cwd=cwd, env=env, timeout=check.timeout)
        status = PASS if completed.returncode == 0 else FAIL
        exit_code: int | None = completed.returncode
    except RunTimeout:
        return outcome(TIMEOUT, TIMEOUT_EXIT_CODE, started, timed_out=True, digests=digests)
    except Exception:
        return outcome(FAIL, None, started, digests=digests)
    return outcome(status, exit_code, started, digests=digests)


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
) -> TriggerRun:
    del phase, records
    config = load_project_config(root)
    env = dict(os.environ)
    if trigger == LAND_TRIGGER and config.ci.python:
        env["UV_PYTHON"] = config.ci.python
    run = runner if runner is not None else _shell
    source = _path_source(root, trigger, changed_paths, base)

    def settle(selected: SelectedCheck) -> CheckOutcome:
        return partial(run_check, root, selected, env, run, source, reuse, revision)()

    outcomes = tuple(_collect(settle(s), on_outcome) for s in select_checks(config, trigger))
    timings: list[LevelTiming] = []
    for level in config.levels.values():
        if level.trigger != trigger:
            continue
        spent = sum(o.duration_s for o in outcomes if level.name in o.levels)
        timings.append(LevelTiming(level.name, spent, level.budget, spent > level.budget))
    return TriggerRun(outcomes=outcomes, levels=tuple(timings))
