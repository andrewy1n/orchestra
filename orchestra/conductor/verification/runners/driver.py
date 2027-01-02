"""Start, poll, limit and collect one check runner, cancelling unfinished handles."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, replace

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
    finished = False
    try:
        try:
            handle = adapter.start(replace(context, timeout_s=timeout_s), admit)
        except RunnerAdmissionError:
            raise
        except TimeoutError:
            elapsed = max(0.0, clock() - started - max(0.0, queue_s() - queue_before))
            return DriverResult(None, True, elapsed)
        except Exception as error:
            queue_delta = max(0.0, queue_s() - queue_before)
            elapsed = max(0.0, clock() - started - queue_delta)
            if elapsed >= timeout_s:
                return DriverResult(None, True, elapsed)
            raise RunnerFault(runner_name, error) from error
        start_wall = clock() - started
        queue_delta = max(0.0, queue_s() - queue_before)
        active = max(0.0, start_wall - queue_delta)
        if active >= timeout_s:
            return DriverResult(None, True, active)
        deadline = started + timeout_s + queue_delta
        while True:
            remaining = deadline - clock()
            if remaining <= 0:
                return DriverResult(None, True, max(0.0, clock() - started - queue_delta))
            try:
                done = adapter.poll(handle)
            except RunnerAdmissionError:
                raise
            except Exception as error:
                raise RunnerFault(runner_name, error) from error
            if done:
                remaining = deadline - clock()
                if remaining <= 0:
                    return DriverResult(None, True, max(0.0, clock() - started - queue_delta))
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
            sleep(min(_POLL_S, remaining))
    finally:
        if handle is not None and not finished:
            try:
                adapter.cancel(handle)
            except RunnerAdmissionError:
                raise
            except Exception as error:
                raise RunnerFault(runner_name, error) from error
