"""Per-test-file durations and the machine speed that scales them."""

from __future__ import annotations

import json
import math
import os
import re
import statistics
import tempfile
import xml.etree.ElementTree as ElementTree
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from orchestra.canon.check_run import CheckRun
from orchestra.canon.types import JsonObject, JsonValue
from orchestra.tools.cli_tool import ProcessLock
from orchestra.tools.errors import OrchestraError

TIMES_FILENAME = "test-times.json"
SCHEMA_VERSION = 1
DEFAULT_SECONDS = 1.0
DEFAULT_SPEED = 1.0
REMOTE_FACTOR = 2.5
MAX_SPEED_SAMPLES = 20
_DURATION_LINE = re.compile(r"(?:^|\s)(\d+(?:\.\d+)?)s\s+(setup|call|teardown)\s+(\S.*?)\s*$")
_WORKERS_LINE = re.compile(r"(?:^|\s)(\d+)\s+workers?\s+\[\d+\s+items?\]")
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


class TestTimesError(OrchestraError, ValueError):
    """The stored test-times file is absent or unusable."""


class DurationLogError(OrchestraError, ValueError):
    """The duration log is missing, unreadable, or holds no duration line."""


@dataclass(frozen=True)
class TestTimes:
    local: dict[str, float]
    ci: dict[str, float]
    speed_samples: tuple[float, ...] = ()

    @property
    def machine_speed(self) -> float:
        samples = self.speed_samples[-MAX_SPEED_SAMPLES:]
        return float(statistics.median(samples)) if samples else DEFAULT_SPEED

    def seconds_of(self, file: str) -> float:
        if file in self.local:
            return self.local[file]
        if file in self.ci:
            return self.ci[file]
        return DEFAULT_SECONDS

    def seconds_for(self, files: Sequence[str]) -> float:
        return sum(self.seconds_of(file) for file in files)

    def remote_seconds_of(self, file: str) -> float:
        local = self.local.get(file)
        ci = self.ci.get(file)
        if ci is not None and (local is None or ci >= local):
            return ci
        if local is not None:
            return REMOTE_FACTOR * local
        return DEFAULT_SECONDS

    def remote_seconds_for(self, files: Sequence[str]) -> float:
        return sum(self.remote_seconds_of(file) for file in files)

    def remote_seconds(self, file: str) -> float:
        return self.remote_seconds_of(file)


@dataclass(frozen=True)
class DurationLog:
    files: dict[str, float]
    workers: int | None = None


def _number(path: Path, value: JsonValue, field: str, *, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TestTimesError(f"malformed test times {path}: {field} must be a number")
    number = float(value)
    if not math.isfinite(number) or number < 0 or (positive and number <= 0):
        raise TestTimesError(f"malformed test times {path}: {field} is out of range")
    return number


def _seconds_map(path: Path, value: JsonValue, field: str) -> dict[str, float]:
    if not isinstance(value, dict):
        raise TestTimesError(f"malformed test times {path}: {field} must be an object")
    result: dict[str, float] = {}
    for name, seconds in value.items():
        if not name:
            raise TestTimesError(f"malformed test times {path}: invalid {field} path")
        result[name] = _number(path, seconds, f"{field}.{name}")
    return result


def read_test_times(path: Path) -> TestTimes:
    """Read `path`, treating an absent file as no recorded times."""
    try:
        text = path.read_text(encoding="utf-8")
    # nosemgrep: orchestra.fail-loud-except -- an absent times file has no recorded times
    except FileNotFoundError:
        return TestTimes({}, {})
    except (OSError, UnicodeDecodeError) as error:
        raise TestTimesError(f"malformed test times {path}: {error}") from error
    try:
        document: JsonValue = json.loads(text)
    except json.JSONDecodeError as error:
        raise TestTimesError(f"malformed test times {path}: {error}") from error
    if not isinstance(document, dict):
        raise TestTimesError(f"malformed test times {path}: invalid structure")
    version = document.get("schema_version")
    if type(version) is not int or version != SCHEMA_VERSION:
        raise TestTimesError(f"malformed test times {path}: invalid schema version")
    local = _seconds_map(path, document.get("local"), "local")
    ci = _seconds_map(path, document.get("ci"), "ci")
    raw_samples = document.get("speed_samples")
    if not isinstance(raw_samples, list):
        raise TestTimesError(f"malformed test times {path}: speed_samples must be a list")
    samples = tuple(_number(path, value, "speed_samples", positive=True) for value in raw_samples)
    return TestTimes(local, ci, samples)


def _document(times: TestTimes) -> JsonObject:
    return {
        "schema_version": SCHEMA_VERSION,
        "local": {name: times.local[name] for name in sorted(times.local)},
        "ci": {name: times.ci[name] for name in sorted(times.ci)},
        "speed_samples": list(times.speed_samples),
    }


def _write_test_times(path: Path, times: TestTimes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(_document(times), indent=2, sort_keys=True) + "\n"
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".test-times-")
    temporary_path = Path(temporary)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as writer:
            writer.write(text)
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)


def update_test_times(path: Path, update: Callable[[TestTimes], TestTimes]) -> TestTimes:
    """Apply `update` to the times file under a lock shared by concurrent writers."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with ProcessLock.open(path.parent) as lock:
        lock.acquire()
        updated = update(read_test_times(path))
        _write_test_times(path, updated)
        return updated


def unrecorded_times(path: Path, error: Exception) -> str:
    return f"test times not recorded in {path}: {error}"


def estimate_seconds(path: Path, files: Sequence[str]) -> float:
    return read_test_times(path).seconds_for(files)


def junit_node_id(classname: str, name: str, files: Sequence[str]) -> str:
    """Turn a JUnit classname into a pytest node id when the test file is known."""
    modules = {path[:-3].replace("/", "."): path for path in files if path.endswith(".py")}
    parts = classname.split(".") if classname else []
    for end in range(len(parts), 0, -1):
        path = modules.get(".".join(parts[:end]))
        if path is None:
            continue
        return "::".join((path, *parts[end:], name))
    if classname:
        return f"{classname}::{name}" if name else classname
    return name


def _junit_file(case: ElementTree.Element, files: Sequence[str]) -> str | None:
    node = junit_node_id(case.get("classname") or "", case.get("name") or "", files)
    head = node.split("::", 1)[0]
    if head.endswith(".py"):
        return head
    raw = case.get("file")
    if isinstance(raw, str) and raw.endswith(".py"):
        return raw.removeprefix("./")
    return None


def parse_junit_text_durations(text: str, files: Sequence[str] = ()) -> dict[str, float]:
    if not text:
        return {}
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError as error:
        raise ValueError(f"pytest junit report is not valid XML: {error}") from error
    totals: dict[str, float] = {}
    for case in root.iter("testcase"):
        raw_time = case.get("time")
        if raw_time is None:
            continue
        try:
            seconds = float(raw_time)
        # nosemgrep: orchestra.fail-loud-except -- a testcase with a bad time has no duration to record
        except ValueError:
            continue
        if not math.isfinite(seconds) or seconds < 0:
            continue
        file = _junit_file(case, files)
        if file is None:
            continue
        totals[file] = totals.get(file, 0.0) + seconds
    return totals


def parse_junit_durations(report: Path, files: Sequence[str] = ()) -> dict[str, float]:
    if not report.is_file() or report.stat().st_size == 0:
        return {}
    return parse_junit_text_durations(report.read_text(encoding="utf-8", errors="replace"), files)


def record_junit_reports(
    path: Path,
    reports: Sequence[tuple[Path, Sequence[str]]],
    *,
    target: Literal["local", "ci"] = "local",
    ci: bool = False,
) -> TestTimes:
    """Replace the local or CI seconds of each file named by the given JUnit reports."""
    totals: dict[str, float] = {}
    for report, files in reports:
        for file, seconds in parse_junit_durations(report, files).items():
            totals[file] = totals.get(file, 0.0) + seconds
    return _record_totals(path, totals, target="ci" if ci else target)


def record_junit_text_reports(
    path: Path,
    reports: Sequence[tuple[str, Sequence[str]]],
    *,
    target: Literal["local", "ci"] = "local",
) -> TestTimes:
    totals: dict[str, float] = {}
    for text, files in reports:
        for file, seconds in parse_junit_text_durations(text, files).items():
            totals[file] = totals.get(file, 0.0) + seconds
    return _record_totals(path, totals, target=target)


def _record_totals(
    path: Path, totals: dict[str, float], *, target: Literal["local", "ci"]
) -> TestTimes:
    if not totals:
        return read_test_times(path)

    def apply(current: TestTimes) -> TestTimes:
        if target == "ci":
            ci = dict(current.ci)
            ci.update(totals)
            return TestTimes(dict(current.local), ci, current.speed_samples)
        local = dict(current.local)
        local.update(totals)
        return TestTimes(local, dict(current.ci), current.speed_samples)

    return update_test_times(path, apply)


def record_ci_junit_reports(path: Path, reports: Sequence[tuple[Path, Sequence[str]]]) -> TestTimes:
    return record_junit_reports(path, reports, target="ci")


def record_ci_junit_text_reports(
    path: Path, reports: Sequence[tuple[str, Sequence[str]]]
) -> TestTimes:
    return record_junit_text_reports(path, reports, target="ci")


record_remote_junit_reports = record_ci_junit_reports
record_remote_junit_text_reports = record_ci_junit_text_reports


def parse_duration_log(text: str) -> DurationLog:
    """Read pytest duration lines from plain output or `gh run view --log` output."""
    files: dict[str, float] = {}
    workers: list[int] = []
    for raw_line in text.splitlines():
        line = _ANSI.sub("", raw_line).rstrip("\r")
        worker_match = _WORKERS_LINE.search(line)
        if worker_match is not None:
            count = int(worker_match.group(1))
            if count > 0:
                workers.append(count)
        match = _DURATION_LINE.search(line)
        if match is None:
            continue
        seconds = float(match.group(1))
        node = match.group(3).strip()
        if not node:
            continue
        file = node.split("::", 1)[0].strip().removeprefix("./")
        if not file:
            continue
        files[file] = files.get(file, 0.0) + seconds
    return DurationLog(files, max(workers) if workers else None)


def read_duration_log(path: Path) -> DurationLog:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as error:
        raise DurationLogError(f"cannot read duration log {path}: {error}") from error
    log = parse_duration_log(text)
    if not log.files:
        raise DurationLogError(f"no pytest duration line in {path}")
    return log


def default_worker_count() -> int:
    requested = os.environ.get("PYTEST_XDIST_AUTO_NUM_WORKERS")
    if requested is not None:
        try:
            value = int(requested)
        except ValueError:
            value = 0
        if value > 0:
            return value
    cpus = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count()
    return max(1, (cpus or 1) // 2)


def _body(run: CheckRun) -> JsonObject | None:
    raw = run.record.get("body") or ""
    if not raw.strip():
        return None
    try:
        value: JsonValue = json.loads(raw)
    # nosemgrep: orchestra.fail-loud-except -- a body that is not JSON holds no earlier result
    except (json.JSONDecodeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _body_files(body: JsonObject) -> tuple[str, ...] | None:
    raw = body.get("files")
    if not isinstance(raw, list):
        return None
    files = [item for item in raw if isinstance(item, str)]
    return tuple(files) if len(files) == len(raw) else None


def _body_workers(body: JsonObject) -> int | None:
    for key in ("workers", "worker_count", "num_workers"):
        value = body.get(key)
        if type(value) is int and value > 0:
            return value
    groups = body.get("groups")
    if isinstance(groups, list):
        counts = [
            group.get("workers")
            for group in groups
            if isinstance(group, dict) and type(group.get("workers")) is int
        ]
        positive = [count for count in counts if isinstance(count, int) and count > 0]
        if positive:
            return max(positive)
    return None


def _speed_samples(
    times: TestTimes, runs: Sequence[CheckRun], default_workers: int
) -> tuple[float, ...]:
    ordered = sorted(runs, key=lambda run: (run.write_order, run.recorded_at, run.id))
    samples: list[float] = []
    for run in ordered:
        if (
            run.check_name != "test-impacted"
            or run.result != "pass"
            or run.reused_from is not None
            or run.duration_s is None
            or not math.isfinite(run.duration_s)
            or run.duration_s <= 0
        ):
            continue
        body = _body(run)
        if body is None:
            continue
        files = _body_files(body)
        if not files:
            continue
        workers = _body_workers(body) or default_workers
        predicted = times.seconds_for(files) / workers
        if predicted <= 0 or not math.isfinite(predicted):
            continue
        sample = run.duration_s / predicted
        if math.isfinite(sample) and sample > 0:
            samples.append(sample)
    return tuple(samples[-MAX_SPEED_SAMPLES:])


def seed_test_times(path: Path, log: DurationLog, check_runs: Sequence[CheckRun]) -> TestTimes:
    """Store the log's CI seconds and machine-speed samples from recorded passes."""
    default_workers = log.workers or default_worker_count()

    def apply(current: TestTimes) -> TestTimes:
        ci = dict(current.ci)
        ci.update(log.files)
        merged = TestTimes(dict(current.local), ci, current.speed_samples)
        samples = _speed_samples(merged, check_runs, default_workers)
        return TestTimes(merged.local, merged.ci, samples)

    return update_test_times(path, apply)
