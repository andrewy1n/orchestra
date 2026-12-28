"""Run a test command and read one JUnit outcome per requested id."""

from __future__ import annotations

import os
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import IO, Literal
from xml.etree.ElementTree import Element

from orchestra.tools import CliTool, ToolTimeoutError, pinned_code


@dataclass(frozen=True)
class FileRun:
    outcomes: dict[str, str]
    report_written: bool
    timed_out: bool


def run_tests(
    worktree: Path | str,
    test_ids: Sequence[str],
    runner: Sequence[str],
    timeout: float | None = None,
) -> dict[str, str]:
    """Start ``runner`` in ``worktree`` and return each id's JUnit outcome.

    The argv element that is exactly ``{tests}`` expands to one argument per
    id, in order. ``{report}`` inside an element becomes a temporary XML path.
    The child environment is a copy of this process with ``PYTHONPATH`` and
    ``PYTEST_ADDOPTS`` removed. When ``timeout`` seconds pass, the runner's
    process group is killed and every id reads ``errored``. The group is also
    killed when the call leaves early, so no test child outlives it.
    """
    fd, report = tempfile.mkstemp(suffix=".xml")
    os.close(fd)
    timed_out, _ = _execute(worktree, _expand(runner, test_ids, report), timeout)
    if timed_out:
        return {test_id: "errored" for test_id in test_ids}
    grouped = _read_report(report)
    return {test_id: _collapse(grouped.get(test_id, ())) for test_id in test_ids}


def run_file_cases(
    worktree: Path | str,
    test_file: str,
    runner: Sequence[str],
    timeout: float | None = None,
    *,
    env: Mapping[str, str] | None = None,
) -> FileRun:
    """Run ``runner`` on one test file and return the outcome of every testcase.

    Node ids read ``<file>::<Class>::<name>``. A collection error reads as the
    bare ``test_file`` id. ``report_written`` is false when the runner left no
    report, which separates a crashed runner from a file with no tests.
    ``env`` replaces named variables in the child environment.
    """
    fd, report = tempfile.mkstemp(suffix=".xml")
    os.close(fd)
    try:
        timed_out, _ = _execute(worktree, _expand(runner, [test_file], report), timeout, env)
        written = Path(report).stat().st_size > 0
        grouped = {} if timed_out else _read_cases(report, test_file)
    finally:
        Path(report).unlink(missing_ok=True)
    return FileRun(
        outcomes={node_id: _collapse(statuses) for node_id, statuses in grouped.items()},
        report_written=written and not timed_out,
        timed_out=timed_out,
    )


@dataclass(frozen=True)
class CaseReport:
    node_id: str
    status: Literal["passed", "failure", "error", "skipped"]
    text: str


@dataclass(frozen=True)
class CaseRun:
    cases: tuple[CaseReport, ...]
    report_written: bool
    timed_out: bool
    exit_code: int | None
    log: str


def run_case(
    worktree: Path | str,
    test_id: str,
    runner: Sequence[str],
    timeout: float | None = None,
) -> CaseRun:
    """Run ``runner`` on one test id and return every testcase of its JUnit report.

    ``log`` holds what the runner printed. A node id reads
    ``<file>::<Class>::<name>``, or the bare file for a collection error.
    """
    test_file = test_id.split("::", 1)[0]
    fd, report = tempfile.mkstemp(suffix=".xml")
    os.close(fd)
    fd, log_path = tempfile.mkstemp(suffix=".log")
    try:
        with os.fdopen(fd, "wb") as log_file:
            timed_out, code = _execute(
                worktree, _expand(runner, [test_id], report), timeout, log=log_file
            )
        written = Path(report).stat().st_size > 0
        cases = () if timed_out or not written else _read_reports(report, test_file)
        log = Path(log_path).read_text(encoding="utf-8", errors="replace")
    finally:
        Path(report).unlink(missing_ok=True)
        Path(log_path).unlink(missing_ok=True)
    return CaseRun(cases, written and not timed_out, timed_out, code, log)


def _read_reports(path: str, test_file: str) -> tuple[CaseReport, ...]:
    reports: list[CaseReport] = []
    for case in ET.parse(path).getroot().iter():
        if _local(case.tag) != "testcase":
            continue
        found = {
            _local(child.tag): "\n".join(
                item for item in (child.get("message"), child.text) if item
            )
            for child in case
            if _local(child.tag) in ("failure", "error", "skipped")
        }
        status: Literal["passed", "failure", "error", "skipped"] = "passed"
        for kind in ("error", "failure", "skipped"):
            if kind in found:
                status = kind
                break
        reports.append(CaseReport(_node_id(case, test_file), status, "\n".join(found.values())))
    return tuple(reports)


def _execute(
    worktree: Path | str,
    argv: Sequence[str],
    timeout: float | None,
    env_overlay: Mapping[str, str] | None = None,
    log: IO[bytes] | None = None,
) -> tuple[bool, int | None]:
    """Return whether the run timed out, and its exit code when it finished."""
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env.pop("PYTEST_ADDOPTS", None)
    if env_overlay is not None:
        env.update(env_overlay)
    if log is None:
        with open(os.devnull, "wb") as sink:
            return _execute(worktree, argv, timeout, env_overlay, sink)
    handle = CliTool(Path(worktree)).start_process(
        argv, env=pinned_code.without_pin(env), stdout=log
    )
    try:
        return False, handle.wait(timeout)
    except ToolTimeoutError:
        return True, None
    finally:
        handle.kill_group()
        handle.wait()


def _expand(runner: Sequence[str], test_ids: Sequence[str], report: str) -> list[str]:
    argv: list[str] = []
    for element in runner:
        if element == "{tests}":
            argv.extend(test_ids)
        else:
            argv.append(element.replace("{report}", report))
    return argv


def _read_cases(path: str, test_file: str) -> dict[str, list[str]]:
    report = Path(path)
    if not report.is_file() or report.stat().st_size == 0:
        return {}
    grouped: dict[str, list[str]] = {}
    for case in ET.parse(path).getroot().iter():
        if _local(case.tag) != "testcase":
            continue
        node_id = _node_id(case, test_file)
        grouped.setdefault(node_id, []).append(_status(case))
    return grouped


def _node_id(case: Element, test_file: str) -> str:
    name = case.get("name") or ""
    classname = case.get("classname")
    if not classname:
        return test_file
    joined = _joined_id(case.get("file") or test_file, classname, name)
    return joined if joined is not None else f"{test_file}::{name}"


def _read_report(path: str) -> dict[str, list[str]]:
    report = Path(path)
    if not report.is_file() or report.stat().st_size == 0:
        return {}
    grouped: dict[str, list[str]] = {}
    for case in ET.parse(path).getroot().iter():
        if _local(case.tag) != "testcase":
            continue
        status = _status(case)
        for key in _keys(case):
            grouped.setdefault(key, []).append(status)
    return grouped


def _collapse(statuses: Sequence[str]) -> str:
    if not statuses:
        return "not_run"
    if "errored" in statuses:
        return "errored"
    if "assertion_failed" in statuses:
        return "assertion_failed"
    if "not_run" in statuses:
        return "not_run"
    return "passed"


def _status(case: Element) -> str:
    children = {_local(child.tag) for child in case}
    if "error" in children:
        return "errored"
    if "failure" in children:
        return "assertion_failed"
    if "skipped" in children:
        return "not_run"
    return "passed"


def _keys(case: Element) -> list[str]:
    name = case.get("name")
    keys: list[str] = []
    if name is not None:
        keys.append(name)
    file_name = case.get("file")
    if not file_name:
        return keys
    joined = _joined_id(file_name, case.get("classname"), name or "")
    if joined is not None and joined not in keys:
        keys.append(joined)
    return keys


def _joined_id(file_name: str, classname: str | None, name: str) -> str | None:
    if classname is None:
        return None
    stem = PurePosixPath(file_name).with_suffix("").as_posix().replace("/", ".")
    if classname == stem:
        remainder = ""
    elif classname.startswith(stem + "."):
        remainder = classname[len(stem) + 1 :]
    else:
        return None
    segments = [part for part in remainder.split(".") if part]
    return "::".join([file_name, *segments, name])


def _local(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag
