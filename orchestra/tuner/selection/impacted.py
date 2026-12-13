"""Task-close check that runs the tests covering the task diff."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path, PurePosixPath

from orchestra.canon.project_config import ProjectConfig
from orchestra.canon.types import JsonObject, JsonValue
from orchestra.canon.workspace import Access, Workspace, data_dir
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
    CoverageMapError,
    FullSuite,
    read_coverage_map,
    unmapped_needs_full_suite,
)
from orchestra.tuner.selection.settings import (
    PLUGIN_ID,
    always_patterns,
    base_branch,
    full_suite_checks,
    max_map_age_days,
    source_roots,
    validate,
)

_SECONDS_PER_DAY = 86400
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
    project = Workspace.resolve(start, access=Access.READ).open()
    return data_dir(project) / MAP_FILENAME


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
        validate(config)

    def execution_definition(self, config: ProjectConfig) -> JsonObject:
        definition: JsonObject = {
            "runner_argv": _json_strings(_with_auto(config.runner)),
            "always": _json_strings(always_patterns(config)),
            "base": base_branch(config),
            "full_suite": _json_strings(full_suite_checks(config)),
            "source_roots": _json_strings(source_roots(config)),
            "max_map_age_days": max_map_age_days(config),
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
        chosen = _choose(config, context, self._map_path or coverage_map_path(context.root))
        if isinstance(chosen, FullSuite):
            return _run_full(config, context, runner, chosen)
        return _run_selected(config, context, runner, chosen)


def _choose(
    config: ProjectConfig, context: PluginContext, map_path: Path
) -> tuple[str, ...] | FullSuite:
    root = context.root
    phase_branch = context.base_revision
    head = context.phase_head
    task_changes = changed_files(root, phase_branch, head)
    tracked = _tracked(root, head)
    forced = _suite_wide(task_changes, tracked)
    if forced is not None:
        return forced
    base = base_branch(config)
    base_tip = _resolve_base(root, base)
    coverage = read_coverage_map(map_path)
    phase_changes = _phase_changes(root, phase_branch, base)
    _require_fresh(root, map_path, coverage, base, base_tip, max_map_age_days(config))
    return choose_tests(
        coverage,
        task_changes,
        phase_changes,
        test_roots(root, head),
        always_patterns(config),
        tracked,
        source_roots=source_roots(config),
    )


def _resolve_base(root: Path, base: str) -> str:
    tip = Git(root).resolve(base)
    if tip is None:
        raise ValueError(f"[verify.test-impacted].base {base} does not resolve in {root}")
    return tip


def _require_fresh(
    root: Path, map_path: Path, coverage: CoverageMap, base: str, base_tip: str, max_days: int
) -> None:
    """Fail when ``base`` has moved on more than ``max_days`` past the map's commit."""
    git = Git(root)
    try:
        built = int(git.text("show", "-s", "--format=%ct", coverage.commit).strip())
    except ToolError as error:
        raise CoverageMapError(
            f"coverage map {map_path} was built at {coverage.commit}, which is not in this "
            f"clone; fetch {base}"
        ) from error
    tip = int(git.text("show", "-s", "--format=%ct", base_tip).strip())
    behind_days = (tip - built) / _SECONDS_PER_DAY
    if behind_days > max_days:
        raise CoverageMapError(
            f"coverage map {map_path} is {behind_days:.0f} days behind {base} "
            f"(limit {max_days}); run `orchestra coverage-map fetch`"
        )


def _phase_changes(root: Path, phase_branch: str, base: str) -> tuple[ChangedFile, ...]:
    """Test files the phase branch adds or changes since ``base``.

    The coverage map is built on ``base``, so it cannot name those files.
    """
    if phase_branch == base:
        return ()
    _resolve_base(root, base)
    return changed_files(root, base, phase_branch)


def choose_tests(
    coverage: CoverageMap,
    task_changes: Sequence[ChangedFile],
    phase_changes: Sequence[ChangedFile],
    roots: Sequence[str],
    patterns: Sequence[str],
    tracked: Sequence[str],
    *,
    source_roots: Sequence[str],
) -> tuple[str, ...] | FullSuite:
    """Return the sorted test files to run, or why the full suite must run."""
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
            if unmapped_needs_full_suite(change.path, source_roots):
                return FullSuite("unmapped-path", change.path)
            continue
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
    for check_id in full_suite_checks(config):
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
