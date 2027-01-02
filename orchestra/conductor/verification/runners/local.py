"""The local check runner: one worker process runs the selected pytest groups."""

from __future__ import annotations

import json
import math
import shutil
import tempfile
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path

from orchestra.canon.types import JsonObject, JsonValue
from orchestra.conductor.verification.levels import budget
from orchestra.conductor.verification.runners.base import RunnerContext, RunnerEstimate
from orchestra.tools import CliTool, pinned_code
from orchestra.tools.cli_tool import ProcessHandle
from orchestra.tools.errors import ToolTimeoutError
from orchestra.tuner.plugins.work import GroupReport, RunnerReport
from orchestra.tuner.selection.durations import (
    MAX_SPEED_SAMPLES,
    TestTimes,
    read_test_times,
    record_junit_reports,
    unrecorded_times,
    update_test_times,
)

_WORKER = "orchestra.conductor.verification.runners.local_worker"
_CANCEL_GRACE_S = 3.0
_PACKAGE_ROOT = Path(__file__).resolve().parents[4]


@dataclass
class _LocalHandle:
    process: ProcessHandle
    directory: Path
    context: RunnerContext


class LocalRunner:
    """Run pytest groups on this host through one worker process."""

    def estimate(self, context: RunnerContext) -> RunnerEstimate:
        path = _times_path(context)
        try:
            times = read_test_times(path) if path is not None else TestTimes({}, {})
        except ValueError as error:
            return RunnerEstimate.unavailable(str(error))
        workers = max(1, context.workers)
        run_s = times.seconds_for(context.work.files) / workers * times.machine_speed
        queue_s = 0.0 if budget.inherited() else budget.predicted_wait()
        return RunnerEstimate(queue_s=queue_s, run_s=run_s)

    def start(self, context: RunnerContext, admit: Callable[[], None]) -> object:
        admit()
        directory = Path(tempfile.mkdtemp(prefix="orchestra-check-runner-"))
        request: JsonObject = {
            "root": str(context.root),
            "groups": [group.to_json() for group in context.work.groups],
            "live_output": None if context.live_output is None else str(context.live_output),
        }
        (directory / "request.json").write_text(
            json.dumps(request, sort_keys=True), encoding="utf-8"
        )
        argv = pinned_code.module_argv(_PACKAGE_ROOT, _WORKER, [str(directory)])
        try:
            with (directory / "worker.log").open("wb") as log:
                process = CliTool(context.root).start_process(
                    argv,
                    cwd=context.root,
                    env=dict(context.env),
                    stdout=log,
                    mark_tree=True,
                )
        except Exception:
            shutil.rmtree(directory, ignore_errors=True)
            raise
        return _LocalHandle(process, directory, context)

    def poll(self, handle: object) -> bool:
        if not isinstance(handle, _LocalHandle):
            raise TypeError("local runner received an unknown handle")
        return (handle.directory / "result.json").is_file() or handle.process.returncode is not None

    def collect(self, handle: object) -> RunnerReport:
        if not isinstance(handle, _LocalHandle):
            raise TypeError("local runner received an unknown handle")
        try:
            if handle.process.returncode is None:
                try:
                    handle.process.wait(timeout=_CANCEL_GRACE_S)
                except ToolTimeoutError as error:
                    raise RuntimeError("local runner worker did not finish") from error
            result_path = handle.directory / "result.json"
            if not result_path.is_file():
                log_path = handle.directory / "worker.log"
                detail = (
                    log_path.read_text(encoding="utf-8", errors="replace")[-1000:].strip()
                    if log_path.is_file()
                    else ""
                )
                suffix = f": {detail}" if detail else ""
                raise RuntimeError(
                    f"local runner worker exited with code {handle.process.returncode} "
                    f"without a result{suffix}"
                )
            answer: JsonValue = json.loads(result_path.read_text(encoding="utf-8"))
            if not isinstance(answer, dict):
                raise RuntimeError("local runner result is not a JSON object")
            error = answer.get("error")
            if isinstance(error, str):
                raise RuntimeError(error)
            raw_groups = answer.get("groups", [])
            if not isinstance(raw_groups, list):
                raise RuntimeError("local runner result groups must be a list")
            report = RunnerReport(
                groups=tuple(GroupReport.from_json(item) for item in raw_groups),
                run_s=_number(answer.get("run_s", 0.0)),
                cancelled=answer.get("cancelled") is True,
            )
            return replace(report, warnings=self._record(handle, report))
        finally:
            shutil.rmtree(handle.directory, ignore_errors=True)

    def cancel(self, handle: object) -> None:
        if not isinstance(handle, _LocalHandle):
            raise TypeError("local runner received an unknown handle")
        try:
            if handle.process.returncode is None:
                handle.process.terminate_group()
                # nosemgrep: orchestra.fail-loud-suppress -- kill_tree follows and ends a process that ignores the signal
                with suppress(ToolTimeoutError):
                    handle.process.wait(timeout=_CANCEL_GRACE_S)
        finally:
            try:
                handle.process.kill_tree()
                handle.process.wait(timeout=_CANCEL_GRACE_S)
            finally:
                shutil.rmtree(handle.directory, ignore_errors=True)

    def _record(self, handle: _LocalHandle, report: RunnerReport) -> tuple[str, ...]:
        if report.timed_out or report.cancelled:
            return ()
        path = _times_path(handle.context)
        if path is None or not report.groups:
            return ()
        reports: list[tuple[Path, tuple[str, ...]]] = []
        for index, group in enumerate(report.groups):
            report_path = handle.directory / f"report-{index}.xml"
            if report_path.is_file():
                reports.append((report_path, group.files))
        if not reports:
            return ()
        try:
            updated = record_junit_reports(path, reports)
        except (OSError, ValueError) as error:
            return (unrecorded_times(path, error),)
        if not math.isfinite(report.run_s) or report.run_s <= 0:
            return ()
        ran_files = tuple(dict.fromkeys(file for group in report.groups for file in group.files))
        workers = max(1, handle.context.workers)
        unscaled = updated.seconds_for(ran_files) / workers
        if not math.isfinite(unscaled) or unscaled <= 0:
            return ()
        sample = report.run_s / unscaled
        if not math.isfinite(sample) or sample <= 0:
            return ()
        try:
            update_test_times(
                path,
                lambda current: TestTimes(
                    current.local,
                    current.ci,
                    (*current.speed_samples, sample)[-MAX_SPEED_SAMPLES:],
                ),
            )
        except (OSError, ValueError) as error:
            return (unrecorded_times(path, error),)
        return ()


def _times_path(context: RunnerContext) -> Path | None:
    if context.times_path is not None:
        return context.times_path
    if context.work.times_path is not None:
        return Path(context.work.times_path)
    return None


def _number(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RuntimeError("local runner result has an invalid run_s")
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise RuntimeError("local runner result has an invalid run_s")
    return number
