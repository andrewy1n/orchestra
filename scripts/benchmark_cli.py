from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import shutil
import sqlite3
import statistics
import sys
import tempfile
import threading
from collections.abc import Callable, Sequence
from contextlib import closing, suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from orchestra.canon.backend import open_backend
from orchestra.canon.config import new_config
from orchestra.canon.record import base_record
from orchestra.canon.schema import SchemaSet
from orchestra.canon.types import JsonObject, JsonValue, get_list, get_string
from orchestra.score.planning.blueprint import compute_contract_sha256
from orchestra.tools.cli_tool import CliTool, ProcessHandle
from orchestra.tools.errors import ToolError
from orchestra.tools.git import Git

ROOT = Path(__file__).resolve().parents[1]
FORMAT = "orchestra-cli-benchmark/1"
FIXTURE_VERSION = "planning-evidence/4"
STAMP = "2026-01-01T00:00:00+00:00"
PROJECT_CONFIG = """[verify.unit]
runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]

[execute]
small_wave_budget_minutes = 15
"""


@dataclass(frozen=True)
class Fixture:
    root: Path
    records: int
    task: str
    record_id: str
    fingerprint: str


def build_fixture(root: Path, size: int = 100, *, real_shape: bool = False) -> Fixture:
    if size < 20:
        raise ValueError("fixture size must be at least 20")
    root.mkdir(parents=True, exist_ok=False)
    Git(root, env=clean_environment()).text("init", "-q")
    (root / "orchestra.toml").write_text(PROJECT_CONFIG, encoding="utf-8")
    backend = open_backend(root / ".canon")
    snapshots = {
        name: (ROOT / "orchestra" / name / "schemas" / f"{name}.json").read_text()
        for name in ("score", "conductor", "tuner", "composer")
    }
    versions: dict[str, str] = {}
    for name, text in snapshots.items():
        module: JsonValue = json.loads(text)
        if not isinstance(module, dict) or not isinstance(module.get("version"), str):
            raise ValueError(f"invalid schema: {name}")
        version = module["version"]
        if isinstance(version, str):
            versions[name] = version
    config = new_config(versions)
    config["backend"] = "sqlite"
    backend.init(config, snapshots)
    schemas = SchemaSet.load(backend, config)
    count = 0
    signature = hashlib.sha256(
        json.dumps(
            {"schemas": snapshots, "project_config": PROJECT_CONFIG}, sort_keys=True
        ).encode()
    )

    def add(
        record_type: str,
        subject: str,
        payload: JsonObject,
        body: str = "",
        state: str | None = None,
    ) -> str:
        nonlocal count
        count += 1
        record_id = f"rec-00000000-0000-0000-0000-{count:012x}"
        record = base_record(
            schemas.types[record_type],
            subject=subject,
            payload=payload,
            record_id=record_id,
            lifecycle_state=state,
            body=body,
            recorded_at=STAMP,
        )
        signature.update(json.dumps(record, sort_keys=True).encode())
        stored = backend.create_record(record)
        if schemas.types[record_type].lifecycle.appends_only:
            backend.archive_history(stored)
        return record_id

    if real_shape:
        with backend.transaction():
            task, task_id = _seed_real_shape(add)
        return Fixture(root, count, task, task_id, signature.hexdigest())

    first_task = ""
    first_id = ""
    with backend.transaction():
        effort = "benchmark-effort"
        add(
            "score:effort",
            effort,
            {"goal": "Measure CLI planning reads", "kind": "deliver", "status": "open"},
        )
        phase = "benchmark-phase-000"
        phase_count = max(1, size // 100)
        task_count = (size - 1 - phase_count * 2) // 4
        for phase_index in range(phase_count):
            phase = f"benchmark-phase-{phase_index:03d}"
            requirements: list[JsonValue] = [f"R{i}" for i in range(1, 6)]
            contract = "### Requirements\n\n" + "\n".join(
                f"R{i}: Task {i} produces its result." for i in range(1, 6)
            )
            add(
                "score:phase",
                phase,
                {"title": phase, "ordinal": phase_index + 1, "effort": effort},
                "## Problem\n\nMeasure planning reads.\n\n## Approach\n\nUse fixed fixtures.\n\n## Exit criteria\n\nAll criteria pass.\n",
            )
            add(
                "score:blueprint",
                phase,
                {
                    "phase": phase,
                    "effort": effort,
                    "domain": "general",
                    "requirements": requirements,
                    "template_version": 1,
                    "contract_sha256": compute_contract_sha256(contract),
                },
                f"## Contract\n\n{contract}\n\n## Implementation Plan\n\nFixed benchmark plan.\n",
            )
        for task_index in range(task_count):
            phase = f"benchmark-phase-{task_index % phase_count:03d}"
            task = f"benchmark-task-{task_index:04d}"
            requirement = f"R{task_index % 5 + 1}"
            deps: list[JsonValue] = (
                [f"benchmark-task-{task_index - phase_count:04d}"]
                if task_index >= phase_count
                else []
            )
            task_id = add(
                "score:work-item",
                task,
                {
                    "title": task,
                    "phase": phase,
                    "effort": effort,
                    "kind": "deliver",
                    "assignee": "",
                    "requirements": [requirement],
                    "depends_on": deps,
                },
                "## Description\n\nProduce the fixed benchmark result.\n\n## Approach\n\nRun the acceptance check.\n",
                "done" if task_index % 3 else "planned",
            )
            if not first_task:
                first_task, first_id = task, task_id
            for run in range(3):
                add(
                    "tuner:check-run",
                    f"{task}-run-{run}",
                    {
                        "criterion_id": task_id,
                        "revision": "benchmark-revision",
                        "result": "fail" if run == 0 else "pass",
                        "effort": effort,
                        "phase": phase,
                        "method": "check",
                        "signed_by": "",
                        "requirement": requirement,
                        "evidence_kind": "unit",
                    },
                )
        while count < size:
            add(
                "tuner:check-run",
                f"benchmark-extra-{count}",
                {
                    "criterion_id": "benchmark-history",
                    "revision": "benchmark-revision",
                    "result": "pass",
                    "effort": effort,
                    "phase": phase,
                    "method": "check",
                    "signed_by": "",
                },
            )
    return Fixture(root, count, first_task, first_id, signature.hexdigest())


AddRecord = Callable[[str, str, JsonObject, str, str | None], str]


def _seed_real_shape(add: AddRecord) -> tuple[str, str]:
    # Match the published store totals. Model the remaining history with
    # multiple paired dispatch/report attempts and acceptance criteria per task.
    efforts = [f"benchmark-effort-{index:02d}" for index in range(18)]
    phases = [f"benchmark-phase-{index:03d}" for index in range(270)]
    for effort in efforts:
        add(
            "score:effort",
            effort,
            {"goal": "Measure CLI planning reads", "kind": "deliver", "status": "open"},
            "",
            None,
        )
    contract = "### Requirements\n\nR1: Produce the fixed benchmark result."
    for index, phase in enumerate(phases):
        effort = efforts[index % len(efforts)]
        done = index >= 20
        add(
            "score:phase",
            phase,
            {"title": phase, "ordinal": index // len(efforts) + 1, "effort": effort},
            "## Problem\n\nMeasure planning reads.\n\n## Approach\n\nUse fixed fixtures.\n\n## Exit criteria\n\nAll criteria pass.\n",
            "done" if done else "in_progress",
        )
        add(
            "score:blueprint",
            phase,
            {
                "phase": phase,
                "effort": effort,
                "domain": "general",
                "requirements": ["R1"],
                "template_version": 1,
                "contract_sha256": compute_contract_sha256(contract),
            },
            f"## Contract\n\n{contract}\n\n## Implementation Plan\n\nFixed benchmark plan.\n",
            None,
        )
        if done:
            add(
                "conductor:landing",
                phase,
                {
                    "phase": phase,
                    "effort": effort,
                    "number": index,
                    "url": f"https://example.invalid/pull/{index}",
                    "head_sha": "benchmark-revision",
                    "result": "success",
                },
                "",
                None,
            )

    first_id = ""
    for index in range(1691):
        phase_index = index % len(phases)
        phase = phases[phase_index]
        effort = efforts[phase_index % len(efforts)]
        task = f"benchmark-task-{index:04d}"
        state = "planned" if index < 9 else "in_progress" if index < 15 else "done"
        task_id = add(
            "score:work-item",
            task,
            {
                "title": task,
                "phase": phase,
                "effort": effort,
                "kind": "deliver",
                "assignee": "",
                "requirements": ["R1"],
                "depends_on": [],
            },
            "## Description\n\nProduce the fixed benchmark result.\n\n## Approach\n\nRun the acceptance check.\n",
            state,
        )
        if index == 0:
            first_id = task_id

        acceptances = [
            add(
                "score:acceptance",
                f"{task}-check-{check}",
                {
                    "phase": phase,
                    "effort": effort,
                    "requirement": "R1",
                    "criterion": "The benchmark result is present.",
                    "method": "check",
                    "verify_command": "true",
                },
                "",
                None,
            )
            for check in range(2)
        ]
        attempts = 3 if state == "done" else int(state == "in_progress")
        for attempt in range(attempts):
            event = f"{task}-attempt-{attempt}"
            add(
                "conductor:assignment",
                event,
                {"work_item": task, "executor": "benchmark-executor", "effort": effort},
                "## Orientation\n\nRun the acceptance check.\n",
                None,
            )
            if state == "done":
                add(
                    "conductor:execution-report",
                    event,
                    {
                        "work_item": task,
                        "assignment": event,
                        "effort": effort,
                        "result": "completed",
                        "verdict": "pass",
                        "revision": "benchmark-revision",
                    },
                    "Produced the fixed benchmark result.",
                    None,
                )
        if state == "planned":
            continue
        for run in range(11 if index < 1554 else 10):
            add(
                "tuner:check-run",
                f"{task}-run-{run}",
                {
                    "criterion_id": acceptances[run % len(acceptances)],
                    "revision": "benchmark-revision",
                    "result": "fail" if run == 0 else "pass",
                    "effort": effort,
                    "phase": phase,
                    "method": "check",
                    "signed_by": "",
                    "requirement": "R1",
                    "evidence_kind": "unit",
                },
                "",
                None,
            )
    return "benchmark-task-0000", first_id


def clean_environment() -> dict[str, str]:
    return {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("CANON_", "ORCHESTRA_", "GIT_"))
    }


def command_environment(fixture: Fixture) -> dict[str, str]:
    env = clean_environment()
    env.update(
        {
            "PYTHONPATH": str(ROOT),
            "PYTHONHASHSEED": "0",
            "CANON_STORE": str(fixture.root / ".canon"),
            "ORCHESTRA_STORE": str(fixture.root / ".canon"),
            "CANON_READONLY": "1",
            "ORCHESTRA_BASELINE_DIR": str(fixture.root / "baselines"),
        }
    )
    return env


@dataclass(frozen=True)
class Case:
    name: str
    argv: tuple[str, ...]
    check: str
    ceiling_seconds: float | None = None


HOOK_UNPINNED = ("CANON_STORE", "ORCHESTRA_STORE")
HOOK_CHECKS = ("hook", "hook-cold")

EXIT_CASES = (
    Case("full-validate", ("scripts.benchmark_cli", "_full_validate"), "validate", 8.0),
    Case(
        "hook-stop",
        ("orchestra.cli", "hook-stop", "--claude"),
        "hook",
        0.1,
    ),
    Case("hook-stop-cold", ("orchestra.cli", "hook-stop", "--claude"), "hook-cold"),
    Case("event-latency", ("scripts.benchmark_cli", "_event_latency"), "event"),
)


def copy_fixture(root: Path, snapshot: Path) -> Fixture:
    Git(root, env=clean_environment()).text("init", "-q")
    metadata = root / ".canon"
    metadata.mkdir()
    shutil.copyfile(ROOT / ".canon/config.json", metadata / "config.json")
    shutil.copytree(ROOT / ".canon/schemas", metadata / "schemas")
    shutil.copyfile(ROOT / "orchestra.toml", root / "orchestra.toml")
    database = metadata / "canon.db"
    with (
        closing(sqlite3.connect(f"{snapshot.resolve().as_uri()}?mode=ro", uri=True)) as source,
        closing(sqlite3.connect(database)) as copy,
    ):
        source.backup(copy)
        count = int(copy.execute("SELECT count(*) FROM records").fetchone()[0])
    open_backend(metadata)
    digest = hashlib.sha256()
    with database.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return Fixture(root, count, "", "", digest.hexdigest())


def cases(fixture: Fixture) -> list[Case]:
    return [
        Case("orchestra-help", ("orchestra.cli", "--help"), "orchestra-help"),
        Case("canon-help", ("orchestra.canon", "--help"), "canon-help"),
        Case("canon-get", ("orchestra.canon", "get", "--id", fixture.record_id), "get"),
        Case("canon-list", ("orchestra.canon", "list", "--full"), "list"),
        Case(
            "canon-list-filtered",
            (
                "orchestra.canon",
                "list",
                "--type",
                "score:work-item",
                "--subject",
                fixture.task,
                "--exact-subject",
            ),
            "filtered",
        ),
        Case("canon-validate", ("orchestra.canon", "validate"), "validate"),
        Case("orchestra-status", ("orchestra.cli", "status"), "summary"),
        Case("orchestra-status-count", ("orchestra.cli", "status", "--count"), "count"),
        Case("dashboard-snapshot", ("scripts.benchmark_cli", "_snapshot"), "snapshot"),
        Case("handoff", ("orchestra.cli", "handoff"), "# Project Handoff"),
        Case("plan", ("orchestra.cli", "view", "plan"), "# Project Plan"),
        Case("status", ("orchestra.cli", "view", "status"), "# Project Status"),
        Case("verification", ("orchestra.cli", "view", "verification"), "# Project Verification"),
        Case("brief", ("orchestra.cli", "brief", fixture.task), f"# Brief: {fixture.task}"),
    ]


def validate_output(case: Case, stdout: str, fixture: Fixture) -> str | None:
    if case.check in HOOK_CHECKS:
        return None if stdout.strip() == "{}" else "hook did not return an empty decision"
    if case.check == "event":
        try:
            seconds = float(stdout)
        except ValueError:
            return "event latency is missing"
        return None if math.isfinite(seconds) and seconds > 0 else "invalid event latency"
    if case.check == "summary":
        return (
            None
            if "benchmark-effort" in stdout and "needs-you " in stdout
            else "missing effort summary"
        )
    if case.check == "count":
        return None if stdout.strip().isdecimal() else "missing needs-you count"
    if case.check == "snapshot":
        return None if "benchmark-effort" in stdout else "missing snapshot effort"
    if case.check.endswith("-help"):
        expected = "usage: orchestra" if case.check == "orchestra-help" else "usage: canon"
        return None if expected in stdout else f"missing help usage: {expected}"
    if case.check in ("get", "list", "filtered", "validate"):
        try:
            value: JsonValue = json.loads(stdout)
        except ValueError:
            return "output is not valid JSON"
        if not isinstance(value, dict):
            return "output is not a JSON object"
        if case.check == "validate":
            return (
                None
                if value.get("status") == "valid"
                and value.get("errors") == []
                and value.get("records") == fixture.records
                else "validation did not report a valid store with the expected record count"
            )
        if case.check == "get":
            return (
                None
                if value.get("id") == fixture.record_id and value.get("subject") == fixture.task
                else "lookup returned the wrong record"
            )
        records = get_list(value, "records")
        expected_count = fixture.records if case.check == "list" else 1
        if (
            records is None
            or len(records) != expected_count
            or value.get("count") != expected_count
        ):
            return f"list did not return {expected_count} records"
        if case.check == "filtered" and (
            not isinstance(records[0], dict) or records[0].get("subject") != fixture.task
        ):
            return "filtered list returned the wrong task"
        return None
    if case.name == "handoff":
        markers = (case.check, "Measure CLI planning reads")
    elif case.name == "verification":
        markers = (case.check, fixture.task)
    else:
        markers = (case.check, "benchmark-phase-000", fixture.task, "R1")
    for marker in markers:
        if marker not in stdout:
            return f"missing view content: {marker}"
    return None


def stop_group(process: ProcessHandle) -> None:
    process.terminate_group()
    with suppress(ToolError):
        process.wait(timeout=0.2)
    if process.group_exists:
        process.kill_group()
    process.wait(timeout=5)


def execute(
    argv: Sequence[str], cwd: Path, env: dict[str, str], timeout: float, *, input_text: str = ""
) -> JsonObject:
    runner = CliTool(cwd)
    with (
        tempfile.TemporaryFile() as stdin,
        tempfile.TemporaryFile() as stdout,
        tempfile.TemporaryFile() as stderr,
    ):
        stdin.write(input_text.encode())
        stdin.seek(0)
        start = perf_counter()
        process = runner.start_process(argv, env=env, stdin=stdin, stdout=stdout, stderr=stderr)
        expired = threading.Event()

        def expire() -> None:
            expired.set()
            stop_group(process)

        timer = threading.Timer(timeout, expire)
        timer.start()
        try:
            code = process.wait()
            elapsed = perf_counter() - start
        except BaseException:
            timer.cancel()
            stop_group(process)
            raise
        timer.cancel()
        timed_out = expired.is_set()
        if not timed_out and process.group_exists:
            stop_group(process)
        stdout.seek(0)
        stderr.seek(0)
        out = stdout.read()
        err = stderr.read()
    return {
        "seconds": elapsed,
        "exit_code": code,
        "timed_out": timed_out,
        "stdout": out.decode("utf-8", errors="replace"),
        "stderr": err.decode("utf-8", errors="replace"),
        "stdout_bytes": len(out),
        "stderr_bytes": len(err),
    }


def measure(case: Case, fixture: Fixture, repeat: int, timeout: float) -> JsonObject:
    env = command_environment(fixture)
    argv = case.argv if case.argv[0] == "-c" else ("-m", *case.argv)
    hook_input = ""
    if case.check in HOOK_CHECKS:
        hook_input = json.dumps({"cwd": str(fixture.root), "session_id": "benchmark"})
        cold = case.check == "hook-cold"
        setup = execute(
            (
                sys.executable,
                "-m",
                "scripts.benchmark_cli",
                "_prepare_hook",
                *(("--no-server",) if cold else ()),
            ),
            fixture.root,
            env,
            timeout,
            input_text=hook_input,
        )
        if setup["exit_code"] != 0 or setup["stderr"]:
            raise ValueError(f"hook baseline setup failed: {setup['stderr']}")
        env = {key: value for key, value in env.items() if key not in HOOK_UNPINNED}
    try:
        return _sample(case, fixture, repeat, timeout, env, argv, hook_input)
    finally:
        if case.check in HOOK_CHECKS:
            execute(
                (sys.executable, "-m", "scripts.benchmark_cli", "_stop_hook_server"),
                fixture.root,
                env,
                timeout,
            )


def _sample(
    case: Case,
    fixture: Fixture,
    repeat: int,
    timeout: float,
    env: dict[str, str],
    argv: tuple[str, ...],
    hook_input: str,
) -> JsonObject:
    samples: list[JsonValue] = []
    durations: list[float] = []
    error: str | None = None
    for _ in range(repeat):
        if case.check == "hook-cold":
            execute(
                (sys.executable, "-m", "scripts.benchmark_cli", "_stop_hook_server"),
                fixture.root,
                env,
                timeout,
            )
        try:
            sample = execute(
                (sys.executable, *argv),
                fixture.root,
                env,
                timeout,
                input_text=hook_input,
            )
        except ToolError as exc:
            error = str(exc)
            break
        stdout = get_string(sample, "stdout") or ""
        if sample.get("timed_out"):
            error = f"timeout after {timeout:g} seconds"
        elif sample.get("exit_code") != 0:
            error = f"exit code {sample.get('exit_code')}"
        else:
            error = validate_output(case, stdout, fixture)
        if case.check == "event" and error is None:
            sample["process_seconds"] = sample["seconds"]
            sample["seconds"] = float(stdout)
        if error:
            sample["error"] = error
            sample["stdout_excerpt"] = stdout[-2000:]
            sample["stderr_excerpt"] = (get_string(sample, "stderr") or "")[-2000:]
        del sample["stdout"], sample["stderr"]
        samples.append(sample)
        seconds = sample.get("seconds")
        if isinstance(seconds, (int, float)) and not error:
            durations.append(seconds)
        if error:
            break
    return {
        "case": case.name,
        "argv": ["python", *argv],
        "records": fixture.records,
        "fixture": fixture.fingerprint,
        "status": "fail" if error else "pass",
        "error": error,
        "samples": samples,
        "median_seconds": statistics.median(durations) if durations else None,
        "min_seconds": min(durations) if durations else None,
        "max_seconds": max(durations) if durations else None,
        **(
            {
                "ceiling_seconds": case.ceiling_seconds,
                "target_status": (
                    "unmeasured"
                    if error or not durations
                    else "pass"
                    if max(durations) <= case.ceiling_seconds
                    else "fail"
                ),
            }
            if case.ceiling_seconds is not None
            else {}
        ),
    }


def run_benchmarks(
    sizes: Sequence[int],
    repeat: int,
    timeout: float,
    selected: Sequence[str],
    output: Path,
    *,
    real_shape: bool = False,
    snapshot: Path | None = None,
) -> int:
    if repeat < 1 or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("repeat and timeout must be positive")
    results: list[JsonValue] = []
    report: JsonObject = {
        "format": FORMAT,
        "fixture_version": FIXTURE_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "revision": Git(ROOT, env=clean_environment()).head(),
        "dirty": bool(Git(ROOT, env=clean_environment()).status_porcelain()),
        "environment": {
            "python": platform.python_version(),
            "executable": sys.executable,
            "checkout": str(ROOT),
            "platform": platform.platform(),
            "machine": platform.machine(),
            "cpu_count": os.cpu_count(),
            "load_average": list(os.getloadavg()),
        },
        "repeat": repeat,
        "timeout_seconds": timeout,
        "results": results,
    }
    output = output.resolve()
    if snapshot is not None and output == snapshot.resolve():
        raise ValueError("report output must differ from the input snapshot")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="orchestra-cli-benchmark-") as directory:
        if snapshot is not None:
            fixtures = (copy_fixture(Path(directory), snapshot),)
        elif real_shape:
            fixtures = (build_fixture(Path(directory) / "real-shape", real_shape=True),)
        else:
            fixtures = (build_fixture(Path(directory) / f"store-{size}", size) for size in sizes)
        for fixture in fixtures:
            available = EXIT_CASES if snapshot is not None else cases(fixture)
            unknown = set(selected) - {case.name for case in available}
            if unknown:
                raise ValueError(f"unknown cases: {', '.join(sorted(unknown))}")
            for case in available:
                if selected and case.name not in selected:
                    continue
                result = measure(case, fixture, repeat, timeout)
                results.append(result)
                output.write_text(json.dumps(report, indent=2) + "\n")
                median = result.get("median_seconds")
                timing = (
                    f"{median:.3f}s"
                    if isinstance(median, (int, float))
                    else str(result.get("error"))
                )
                if case.ceiling_seconds is not None:
                    maximum = result.get("max_seconds")
                    if isinstance(maximum, (int, float)):
                        timing += (
                            f" (max {maximum:.3f}s, target ≤ {case.ceiling_seconds:g}s"
                            f" {result['target_status']})"
                        )
                print(
                    f"{fixture.records:6d}  {case.name:22s} {result['status']}: {timing}",
                    flush=True,
                )
    return int(
        any(isinstance(result, dict) and result.get("status") != "pass" for result in results)
    )


def read_report(path: Path) -> JsonObject:
    value: JsonValue = json.loads(path.read_text())
    if (
        not isinstance(value, dict)
        or value.get("format") != FORMAT
        or not isinstance(value.get("results"), list)
    ):
        raise ValueError(f"invalid benchmark report: {path}")
    return value


def compare(before: JsonObject, after: JsonObject) -> list[str]:
    for key in ("format", "fixture_version", "timeout_seconds"):
        if before.get(key) != after.get(key):
            raise ValueError(f"incompatible reports: {key}")

    def rows(report: JsonObject) -> dict[tuple[int, str], JsonObject]:
        result: dict[tuple[int, str], JsonObject] = {}
        for row in get_list(report, "results") or []:
            if not isinstance(row, dict):
                raise ValueError("invalid result row")
            size, name = row.get("records"), row.get("case")
            if not isinstance(size, int) or not isinstance(name, str) or (size, name) in result:
                raise ValueError("invalid or duplicate case")
            result[size, name] = row
        return result

    old, new = rows(before), rows(after)
    if old.keys() != new.keys() or not old:
        raise ValueError("incompatible reports: case sets differ or are empty")
    lines = ["records  case                    before       after       change"]
    for key, previous in old.items():
        current = new[key]
        if previous.get("fixture") != current.get("fixture") or previous.get("argv") != current.get(
            "argv"
        ):
            raise ValueError(f"incompatible fixture or command: {key}")
        a, b = previous.get("median_seconds"), current.get("median_seconds")
        if (
            previous.get("status") == current.get("status") == "pass"
            and isinstance(a, (int, float))
            and isinstance(b, (int, float))
            and a > 0
        ):
            lines.append(
                f"{key[0]:7d}  {key[1]:22s} {a:9.3f}s  {b:9.3f}s  {(b / a - 1) * 100:+7.1f}%"
            )
        else:
            lines.append(
                f"{key[0]:7d}  {key[1]:22s} {previous.get('status')} -> {current.get('status')} (no timing comparison)"
            )
    return lines


def _snapshot() -> int:
    from orchestra.canon.workspace import Access, open_for_command
    from orchestra.views.read.snapshot import load_snapshot

    snapshot = load_snapshot(open_for_command(Path.cwd(), Access.READ))
    print(json.dumps([effort.effort for effort in snapshot.efforts]))
    return 0


def _full_validate() -> int:
    from orchestra.canon.workspace import Access, open_for_command

    project = open_for_command(Path.cwd(), Access.READ)
    errors = project.validate()
    print(
        json.dumps(
            {
                "status": "invalid" if errors else "valid",
                "errors": errors,
                "records": None if errors else len(project.records()),
            }
        )
    )
    return 0


def _prepare_hook(*, server: bool) -> int:
    from orchestra.canon.project import open_store
    from orchestra.stage.hooks import _save_baseline, baseline_path, read_hook_input

    root = Path.cwd()
    open_store(root, store=root / ".canon")
    project = open_store(root, read_only=True)
    data = read_hook_input(sys.stdin)
    _save_baseline(project, root, data)
    path = baseline_path(root, data)
    if path is None or not path.is_file():
        raise ValueError("hook did not save its baseline")
    _write_benchmark_record()
    if server:
        from orchestra.stage import hook_client

        hook_client.ensure_server()
    return 0


def _stop_hook_server() -> int:
    from orchestra.stage import hook_client

    hook_client.shutdown_server()
    return 0


def _write_benchmark_record() -> tuple[float, str]:
    from orchestra.canon.project import open_store

    root = Path.cwd()
    store = root / ".canon"
    if (
        os.environ.get("CANON_STORE") != str(store)
        or not (store / "canon.db").is_file()
        or any(
            (store / name).exists() for name in ("store-binding.json", "store-binding.local.json")
        )
    ):
        raise ValueError("event writes require the benchmark's local store clone")
    writer = open_store(root, store=store)
    writer.create(
        record_type="score:effort",
        subject=f"benchmark-{uuid4().hex}",
        payload={"goal": "Measure event delivery", "kind": "deliver"},
    )
    committed = perf_counter()
    return committed, writer.change_token()


def _event_latency() -> int:
    from asyncio import run, to_thread

    from starlette.types import Message, Scope

    from dashboard.backend.server.app import create_app
    from orchestra.canon.project import open_store

    async def measure_event() -> float:
        target = open_store(Path.cwd(), read_only=True)
        app = create_app(target)
        initial = target.change_token()
        scope: Scope = {
            "type": "http",
            "asgi": {"spec_version": "2.4"},
            "method": "GET",
            "path": "/api/events",
            "headers": [],
            "query_string": b"",
        }
        commit: tuple[float, str] | None = None
        elapsed: float | None = None

        async def receive() -> Message:
            return {"type": "http.disconnect" if elapsed is not None else "http.request"}

        async def send(message: Message) -> None:
            nonlocal commit, elapsed
            received = perf_counter()
            if message["type"] == "http.response.start" and message["status"] != 200:
                raise ValueError(f"events endpoint returned HTTP {message['status']}")
            if message["type"] != "http.response.body" or not message.get("body"):
                return
            body: bytes = message["body"]
            event = body.decode()
            expected = initial if commit is None else commit[1]
            if not event.startswith((f"data: {expected}.", f"data: {expected}\n\n")):
                raise ValueError(f"unexpected event: {event!r}")
            if commit is None:
                commit = await to_thread(_write_benchmark_record)
            elif elapsed is None:
                elapsed = received - commit[0]
            else:
                raise ValueError("events endpoint sent another update after disconnect")

        await app(scope, receive, send)
        if elapsed is None:
            raise ValueError("events endpoint ended before delivering the update")
        return elapsed

    print(run(measure_event()))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Measure CLI processes against fixed temporary stores."
    )
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    run.add_argument("--output", type=Path, required=True)
    shape = run.add_mutually_exclusive_group()
    shape.add_argument("--sizes", nargs="+", type=int, default=[100, 1000, 6000])
    shape.add_argument(
        "--real-shape", action="store_true", help="Use the fixed fixture of about 34,000 records"
    )
    shape.add_argument(
        "--snapshot", type=Path, help="Run exit cases on a private clone of a SQLite snapshot"
    )
    run.add_argument("--repeat", type=int, default=3)
    run.add_argument(
        "--timeout", type=float, help="Seconds per sample (10 scaled, 300 real-shape or snapshot)"
    )
    run.add_argument("--cases", nargs="+", default=[])
    comparison = sub.add_parser("compare")
    comparison.add_argument("before", type=Path)
    comparison.add_argument("after", type=Path)
    sub.add_parser("_snapshot")
    prepare = sub.add_parser("_prepare_hook")
    prepare.add_argument("--no-server", action="store_true")
    sub.add_parser("_stop_hook_server")
    sub.add_parser("_full_validate")
    sub.add_parser("_event_latency")
    args = parser.parse_args(argv)
    try:
        if args.command == "compare":
            print("\n".join(compare(read_report(args.before), read_report(args.after))))
            return 0
        if args.command == "_snapshot":
            return _snapshot()
        if args.command == "_prepare_hook":
            return _prepare_hook(server=not args.no_server)
        if args.command == "_stop_hook_server":
            return _stop_hook_server()
        if args.command == "_full_validate":
            return _full_validate()
        if args.command == "_event_latency":
            return _event_latency()
        if len(set(args.sizes)) != len(args.sizes) or any(size < 20 for size in args.sizes):
            raise ValueError("sizes must be unique integers of at least 20")
        return run_benchmarks(
            args.sizes,
            args.repeat,
            args.timeout
            if args.timeout is not None
            else (300 if args.real_shape or args.snapshot else 10),
            args.cases,
            args.output,
            real_shape=args.real_shape,
            snapshot=args.snapshot,
        )
    except (OSError, ToolError, ValueError) as exc:
        print(f"benchmark: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
