"""Start, poll, limit and collect one check runner, cancelling unfinished handles."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

from orchestra.conductor.verification.runners.base import (
    CheckRunner,
    RunnerAdmissionError,
    RunnerContext,
    RunnerFault,
)
from orchestra.tuner.plugins.work import RunnerReport

_POLL_S = 0.02


@dataclass(frozen=True)
class DriverResult:
    report: RunnerReport | None
    timed_out: bool
    run_s: float


def run_runner(
    adapter: CheckRunner,
    context: RunnerContext,
    admit: Callable[[], None],
    *,
    runner_name: str,
    timeout_s: float,
    queue_s: Callable[[], float] = lambda: 0.0,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> DriverResult:
    if timeout_s <= 0:
        return DriverResult(None, True, 0.0)
    queue_before = queue_s()
    started = clock()
    handle: object | None = None
    try:
        handle = adapter.start(context, admit)
    except RunnerAdmissionError:
        raise
    except Exception as error:
        raise RunnerFault(runner_name, error) from error
    start_wall = clock() - started
    queue_delta = max(0.0, queue_s() - queue_before)
    active = max(0.0, start_wall - queue_delta)
    deadline = clock() + max(0.0, timeout_s - active)
    finished = False
    try:
        while True:
            try:
                done = adapter.poll(handle)
            except RunnerAdmissionError:
                raise
            except Exception as error:
                raise RunnerFault(runner_name, error) from error
            if done:
                try:
                    report = adapter.collect(handle)
                except RunnerAdmissionError:
                    raise
                except Exception as error:
                    raise RunnerFault(runner_name, error) from error
                finished = True
                if report.timed_out:
                    return DriverResult(report, True, report.run_s)
                return DriverResult(report, False, report.run_s)
            remaining = deadline - clock()
            if remaining <= 0:
                return DriverResult(None, True, clock() - started - queue_delta)
            sleep(min(_POLL_S, remaining))
    finally:
        if handle is not None and not finished:
            try:
                adapter.cancel(handle)
            except RunnerAdmissionError:
                raise
            except Exception as error:
                raise RunnerFault(runner_name, error) from error
