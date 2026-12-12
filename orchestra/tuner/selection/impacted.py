"""Task-close check that runs the tests covering the task diff."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path, PurePosixPath

from orchestra.canon.backend import open_backend
from orchestra.canon.errors import StoreError
from orchestra.canon.project import StoreBindingError, open_store
from orchestra.canon.project_config import ProjectConfig
from orchestra.canon.sqlite_backend import SqliteBackend
from orchestra.canon.types import JsonObject, JsonValue
from orchestra.tools import Git, ToolError, run_subprocess
from orchestra.tuner.meta.diff import ChangedFile, changed_files
from orchestra.tuner.meta.output import outcome
from orchestra.tuner.meta.paths import matches_any
from orchestra.tuner.meta.testroots import is_test_module, test_roots
from orchestra.tuner.plugins.api import PluginContext
from orchestra.tuner.plugins.technique import TechniqueResult
from orchestra.tuner.selection.coverage_map import (
    MAP_FILENAME,
    CoverageMap,
    FullSuite,
    read_coverage_map,
)

PLUGIN_ID = "test-impacted"
PHASE_BASE = "main"
FULL_SUITE_CHECKS = ("test-canon", "test-tuner", "test-orchestra")
_POLICY_PATHS = frozenset({"orchestra.toml", "pyproject.toml", "uv.lock"})

Runner = Callable[[Path, Sequence[str]], int]


def run_argv(root: Path, argv: Sequence[str]) -> int:
    """Run one argv in ``root`` and return its exit code."""
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env.pop("PYTEST_ADDOPTS", None)
    result = run_subprocess(
        list(argv),
        cwd=root,
        input=None,
        timeout=None,
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    return result.returncode


def coverage_map_path(root: Path) -> Path:
    """Return ``<store data dir>/coverage-map.json`` for the checkout that owns ``root``."""
    checkout = Git(root).find_primary_checkout()
    start = checkout if checkout is not None else root
    try:
        project = open_store(start, read_only=True)
    except (StoreBindingError, StoreError):
        return start / MAP_FILENAME
    backend = open_backend(project.store_path, read_only=True)
    data_root = backend.data_root if isinstance(backend, SqliteBackend) else project.store_path
    return data_root / MAP_FILENAME


def always_patterns(config: ProjectConfig) -> tuple[str, ...]:
    """Return ``[verify.test-impacted].always``, or no patterns when the key is absent."""
    raw = config.verify_config.get(PLUGIN_ID, {}).get("always", [])
    if not isinstance(raw, list):
        raise ValueError("[verify.test-impacted].always must be a list of glob strings")
    patterns: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item:
            raise ValueError("[verify.test-impacted].always must be a list of glob strings")
        patterns.append(item)
    return tuple(patterns)


class ImpactedPlugin:
    plugin_id: str = PLUGIN_ID

    def __init__(
        self,
        *,
        run: Runner | None = None,
        map_path: Path | None = None,
    ) -> None:
        self._run = run
        self._map_path = map_path

    def validate_config(self, config: ProjectConfig) -> None:
        always_patterns(config)

    def execution_definition(self, config: ProjectConfig) -> JsonObject:
        definition: JsonObject = {
            "runner_argv": _json_strings(_with_auto(config.runner)),
            "always": _json_strings(always_patterns(config)),
            "full_suite": _json_strings(FULL_SUITE_CHECKS),
        }
        return definition

    def validate_result(self, result: TechniqueResult) -> None:
        if result.verdict == "error":
            return
        mode = result.output.get("mode")
        if mode == "selected":
            files = result.output.get("files")
            if not isinstance(files, list) or not all(isinstance(item, str) for item in files):
                raise ValueError("test-impacted selected output must list test files")
            return
        if mode == "full":
            commands = result.output.get("commands")
            if not isinstance(commands, list) or not all(
                isinstance(item, str) for item in commands
            ):
                raise ValueError("test-impacted full output must list commands")
            return
        raise ValueError("test-impacted output mode must be selected or full")

    def run(self, config: ProjectConfig, context: PluginContext) -> TechniqueResult:
        runner = self._run or run_argv
        try:
            patterns = always_patterns(config)
            chosen = _choose(context, self._map_path or coverage_map_path(context.root), patterns)
        except (ToolError, ValueError) as error:
            return outcome("error", PLUGIN_ID, context, str(error))
        if isinstance(chosen, FullSuite):
            return _run_full(config, context, runner, chosen)
        return _run_selected(config, context, runner, chosen)


def _choose(
    context: PluginContext, map_path: Path, patterns: Sequence[str]
) -> tuple[str, ...] | FullSuite:
    root = context.root
    phase_branch = context.base_revision
    head = context.phase_head
    task_changes = changed_files(root, phase_branch, head)
    tracked = _tracked(root, head)
    forced = _suite_wide(task_changes, tracked)
    if forced is not None:
        return forced
    phase_changes = _phase_changes(root, phase_branch)
    if isinstance(phase_changes, FullSuite):
        return phase_changes
    return choose_tests(
        read_coverage_map(map_path),
        task_changes,
        phase_changes,
        test_roots(root, head),
        patterns,
        tracked,
    )


def _phase_changes(root: Path, phase_branch: str) -> tuple[ChangedFile, ...] | FullSuite:
    """Test files the phase branch adds or changes since ``main``.

    The coverage map is built on ``main``, so it cannot name those files.
    """
    if phase_branch == PHASE_BASE:
        return ()
    if Git(root).resolve(PHASE_BASE) is None:
        return FullSuite("missing-phase-base", PHASE_BASE)
    return changed_files(root, PHASE_BASE, phase_branch)


def choose_tests(
    coverage: CoverageMap | FullSuite,
    task_changes: Sequence[ChangedFile],
    phase_changes: Sequence[ChangedFile],
    roots: Sequence[str],
    patterns: Sequence[str],
    tracked: Sequence[str],
) -> tuple[str, ...] | FullSuite:
    """Return the sorted test files to run, or why the full suite must run."""
    if isinstance(coverage, FullSuite):
        return coverage
    forced = _suite_wide(task_changes, tracked)
    if forced is not None:
        return forced
    present = set(tracked)
    selected: set[str] = set()
    for change in task_changes:
        if change.status == "D" or change.path not in present:
            continue
        if is_test_module(change.path, roots):
            selected.add(change.path)
            continue
        mapped = coverage.entries.get(change.path)
        if mapped is None:
            return FullSuite("unmapped-path", change.path)
        selected.update(mapped)
    for change in phase_changes:
        if change.status != "D" and change.path in present and is_test_module(change.path, roots):
            selected.add(change.path)
    for path in tracked:
        if matches_any(path, patterns) and is_test_module(path, roots):
            selected.add(path)
    return tuple(sorted(selected))


def _suite_wide(changes: Sequence[ChangedFile], tracked: Sequence[str]) -> FullSuite | None:
    present = set(tracked)
    for change in changes:
        if change.status == "D" or change.path not in present:
            continue
        if change.path in _POLICY_PATHS or PurePosixPath(change.path).name == "conftest.py":
            return FullSuite("suite-wide-change", change.path)
    return None


def _tracked(root: Path, revision: str) -> tuple[str, ...]:
    listed = Git(root).text("ls-tree", "-r", "--name-only", revision)
    return tuple(listed.splitlines())


def _full_commands(config: ProjectConfig) -> tuple[str, ...]:
    commands: list[str] = []
    for check_id in FULL_SUITE_CHECKS:
        check = config.checks.get(check_id)
        command = None if check is None else check.command
        if command is None:
            raise ValueError(f"full suite check {check_id} has no command")
        commands.append(command)
    return tuple(commands)


def _run_full(
    config: ProjectConfig,
    context: PluginContext,
    runner: Runner,
    reason: FullSuite,
) -> TechniqueResult:
    commands = _full_commands(config)
    codes = [runner(context.root, ["sh", "-c", command]) for command in commands]
    failed = next((code for code in codes if code != 0), None)
    summary = (
        f"full suite command exited {failed}"
        if failed is not None
        else f"full suite ({reason.reason})"
    )
    payload: JsonObject = {
        "mode": "full",
        "reason": reason.reason,
        "detail": reason.detail,
        "commands": _json_strings(commands),
        "exit_codes": _json_ints(codes),
    }
    return outcome(
        "fail" if failed is not None else "pass",
        PLUGIN_ID,
        context,
        summary,
        payload,
    )


def _run_selected(
    config: ProjectConfig,
    context: PluginContext,
    runner: Runner,
    files: tuple[str, ...],
) -> TechniqueResult:
    payload: JsonObject = {"mode": "selected", "files": _json_strings(files)}
    if not files:
        return outcome("pass", PLUGIN_ID, context, "no impacted tests", payload)
    fd, report = tempfile.mkstemp(suffix=".xml")
    os.close(fd)
    try:
        code = runner(context.root, _expand(_with_auto(config.runner), files, report))
    finally:
        Path(report).unlink(missing_ok=True)
    payload["exit_code"] = code
    summary = (
        f"{len(files)} impacted test file(s)" if code == 0 else f"impacted tests exited {code}"
    )
    return outcome("pass" if code == 0 else "fail", PLUGIN_ID, context, summary, payload)


def _json_strings(items: Sequence[str]) -> list[JsonValue]:
    return [item for item in items]


def _json_ints(items: Sequence[int]) -> list[JsonValue]:
    return [item for item in items]


def _with_auto(runner: Sequence[str]) -> list[str]:
    argv = list(runner)
    if "-n" in argv or "--numprocesses" in argv:
        return argv
    try:
        index = argv.index("{tests}")
    except ValueError as error:
        raise ValueError("[verify.unit].runner must include {tests}") from error
    argv[index:index] = ["-n", "auto"]
    return argv


def _expand(runner: Sequence[str], files: Sequence[str], report: str) -> list[str]:
    argv: list[str] = []
    for element in runner:
        if element == "{tests}":
            argv.extend(files)
        else:
            argv.append(element.replace("{report}", report))
    return argv
