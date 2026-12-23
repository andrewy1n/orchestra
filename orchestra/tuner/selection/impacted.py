"""Task-close check that runs the tests covering the task diff."""

from __future__ import annotations

import fnmatch
import os
import shlex
import tempfile
import xml.etree.ElementTree as ElementTree
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from orchestra.canon.project_config import ProjectConfig
from orchestra.canon.types import JsonObject, JsonValue
from orchestra.canon.workspace import Access, Workspace, data_dir
from orchestra.tools import Git, ToolError, pinned_code, pytest_output, run_subprocess
from orchestra.tuner.meta.diff import ChangedFile, changed_files
from orchestra.tuner.meta.output import outcome
from orchestra.tuner.meta.paths import matches_any
from orchestra.tuner.meta.runner import conftest_groups, meta_runner
from orchestra.tuner.meta.testroots import is_test_module, no_recurse_dirs, test_roots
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
    pytest_batches,
    source_roots,
    validate,
)

_SECONDS_PER_DAY = 86400
_POLICY_PATHS = frozenset({"orchestra.toml", "pyproject.toml", "uv.lock"})
_TAIL_LINES = 40
_SUMMARY_IDS = 10

Runner = Callable[[Path, Sequence[str]], "RunResult"]


@dataclass(frozen=True)
class RunResult:
    """Exit code and captured streams from one impacted command."""

    code: int
    stdout: str = ""
    stderr: str = ""


def run_argv(root: Path, argv: Sequence[str]) -> RunResult:
    """Run one argv in ``root`` and return the exit code plus captured output."""
    env = pinned_code.without_pin(os.environ)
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
    return RunResult(result.returncode, result.stdout or "", result.stderr or "")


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
        meta_runner(config)

    def execution_definition(self, config: ProjectConfig) -> JsonObject:
        definition: JsonObject = {
            "runner_argv": _json_strings(_with_auto(meta_runner(config))),
            "always": _json_strings(always_patterns(config)),
            "base": base_branch(config),
            "full_suite": _json_strings(full_suite_checks(config)),
            "source_roots": _json_strings(source_roots(config)),
            "max_map_age_days": max_map_age_days(config),
            "batches": [_json_strings(batch) for batch in pytest_batches(config)],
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
        batches=pytest_batches(config),
        root=root,
        head=head,
        excluded_dirs=no_recurse_dirs(root, head),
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
            f"(limit {max_days}); run `orchestra coverage-map fetch`. If the map stays old, "
            f"the scheduled workflow is failing: fix it, or run "
            f"`orchestra coverage-map build --out {map_path}`"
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
    batches: Sequence[Sequence[str]] = (),
    root: Path | None = None,
    head: str = "",
    excluded_dirs: Sequence[str] = (),
) -> tuple[str, ...] | FullSuite:
    """Return the sorted test files to run, or why the full suite must run."""
    forced = _suite_wide(task_changes, tracked)
    if forced is not None:
        return forced
    present = set(tracked)
    selected: set[str] = set()
    for change in task_changes:
        if change.path.endswith(".py") and (change.status == "D" or change.path not in present):
            continue
        if change.status != "D" and change.path not in present:
            continue
        if change.status != "D" and is_test_module(change.path, roots):
            selected.add(change.path)
            continue
        mapped = coverage.entries.get(change.path) if change.status != "D" else None
        if mapped is None:
            if change.status != "D" and unmapped_needs_full_suite(change.path, source_roots):
                covering = _covering_tests(root, head, coverage, change.path, roots)
                if not covering:
                    return FullSuite("unmapped-path", change.path)
                selected.update(covering)
                continue
            nearby = _fixture_tests(change.path, roots, tracked, batches, excluded_dirs)
            if nearby:
                selected.update(nearby)
            elif _under_test_root(change.path, roots) and not change.path.endswith(".py"):
                return FullSuite("unmapped-fixture", change.path)
            continue
        if not present.issuperset(mapped):
            return FullSuite("retired-test-path", change.path)
        selected.update(mapped)
    for change in phase_changes:
        if change.status != "D" and change.path in present and is_test_module(change.path, roots):
            selected.add(change.path)
    for path in tracked:
        if matches_any(path, patterns) and is_test_module(path, roots):
            selected.add(path)
    return tuple(sorted(selected))


def _excluded_test_dir(path: str, patterns: Sequence[str]) -> bool:
    return any(
        fnmatch.fnmatch(parent.name, pattern) or fnmatch.fnmatch(parent.as_posix(), pattern)
        for parent in PurePosixPath(path).parents[:-1]
        for pattern in patterns
    )


def _covering_tests(
    root: Path | None,
    head: str,
    coverage: CoverageMap,
    path: str,
    roots: Sequence[str],
) -> tuple[str, ...]:
    """Return tests that name ``path``, or tests that cover a mapped file that names it."""
    if root is None or not head:
        return ()
    found: set[str] = set()
    for reader in _readers(root, head, path):
        if is_test_module(reader, roots):
            found.add(reader)
        else:
            found.update(coverage.entries.get(reader, ()))
    return tuple(sorted(found))


def _readers(root: Path, head: str, path: str) -> tuple[str, ...]:
    git = Git(root)
    needles = [path]
    if path.endswith(".py"):
        needles.append(path[:-3].replace("/", "."))
    found: set[str] = set()
    for needle in needles:
        result = git.run("grep", "-l", "-F", "--", needle, head)
        if result.returncode == 1:
            continue
        if result.returncode != 0:
            git.text("grep", "-l", "-F", "--", needle, head)
        listed = result.stdout.strip()
        prefix = f"{head}:"
        for line in listed.splitlines():
            name = line[len(prefix) :] if line.startswith(prefix) else line
            if name and name != path:
                found.add(name)
    return tuple(sorted(found))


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
    codes: list[int] = []
    failures: list[tuple[str, RunResult]] = []
    for command in commands:
        result = runner(context.root, ["sh", "-c", command])
        codes.append(result.code)
        if result.code != 0:
            failures.append((command, result))

    summaries = [f"full suite forced by {reason.reason} {reason.detail}"]
    tails: list[str] = []
    parsed: list[tuple[Path, Path, tuple[str, ...]]] = []
    for command, result in failures:
        tests = _failed_ids(result.stdout, result.stderr)
        tail = _output_tail(result.stdout, result.stderr)
        invocation_dir = _invocation_dir(command, context.root)
        reported_root = pytest_output.pytest_rootdir(
            f"{result.stdout}\n{result.stderr}", invocation_dir
        )
        parsed.append((invocation_dir, reported_root, tests))
        tails.append(tail)
        summaries.append(_failure_summary(f"command exited {result.code} ({command})", tests, tail))

    failed_tests, pytest_root = _aggregate_failed_tests(parsed, context.root)
    payload: JsonObject = {
        "mode": "full",
        "reason": reason.reason,
        "detail": reason.detail,
        "commands": _json_strings(commands),
        "exit_codes": _json_ints(codes),
        "failed_tests": _json_strings(failed_tests),
        "pytest_rootdir": str(pytest_root),
        "output_tail": "\n".join(tail for tail in tails if tail),
    }
    return outcome(
        "fail" if failures else "pass",
        PLUGIN_ID,
        context,
        "; ".join(summaries),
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
    base_runner = _with_auto(meta_runner(config))
    groups = _selected_groups(context.root, pytest_batches(config), files)
    failed: RunResult | None = None
    failed_tests: tuple[str, ...] = ()
    pytest_root = context.root
    ran_groups: list[JsonValue] = []
    for confcutdir, group in groups:
        fd, report = tempfile.mkstemp(suffix=".xml")
        os.close(fd)
        report_path = Path(report)
        try:
            argv = _with_confcutdir(base_runner, confcutdir)
            result = runner(context.root, _expand(argv, group, report))
            junit_ids = _junit_failures(report_path, group) if result.code != 0 else ()
        finally:
            report_path.unlink(missing_ok=True)
        ran_groups.append({"files": _json_strings(group), "exit_code": result.code})
        if result.code != 0:
            failed = result
            reported = _failed_ids(result.stdout, result.stderr)
            failed_tests = reported or junit_ids
            if reported:
                pytest_root = pytest_output.pytest_rootdir(
                    f"{result.stdout}\n{result.stderr}", context.root
                )
            break
    payload["groups"] = ran_groups
    if failed is None:
        payload["exit_code"] = 0
        return outcome(
            "pass",
            PLUGIN_ID,
            context,
            f"selected: {len(files)} impacted test file(s)",
            payload,
        )
    output_tail = _output_tail(failed.stdout, failed.stderr)
    payload["exit_code"] = failed.code
    payload["failed_tests"] = _json_strings(failed_tests)
    payload["pytest_rootdir"] = str(pytest_root)
    payload["output_tail"] = output_tail
    summary = _failure_summary(
        f"selected: impacted tests exited {failed.code}",
        failed_tests,
        output_tail,
    )
    return outcome("fail", PLUGIN_ID, context, summary, payload)


def _batch_confcutdir_rules(
    batches: Sequence[Sequence[str]],
) -> tuple[tuple[str, str], ...]:
    rules: list[tuple[str, str]] = []
    for batch in batches:
        confcutdir: str | None = None
        targets: list[str] = []
        index = 0
        while index < len(batch):
            token = batch[index]
            if token.startswith("--confcutdir="):
                confcutdir = token.split("=", 1)[1]
            elif token == "--confcutdir" and index + 1 < len(batch):
                confcutdir = batch[index + 1]
                index += 1
            elif not token.startswith("-"):
                targets.append(token.rstrip("/"))
            index += 1
        if confcutdir:
            for target in targets:
                rules.append((target, confcutdir))
    rules.sort(key=lambda item: len(item[0]), reverse=True)
    return tuple(rules)


def _confcutdir_for(path: str, rules: Sequence[tuple[str, str]]) -> str | None:
    normalized = PurePosixPath(path).as_posix()
    for prefix, confcutdir in rules:
        if normalized == prefix or normalized.startswith(f"{prefix}/"):
            return confcutdir
    return None


def _selected_groups(
    root: Path,
    batches: Sequence[Sequence[str]],
    files: Sequence[str],
) -> list[tuple[str | None, tuple[str, ...]]]:
    rules = _batch_confcutdir_rules(batches)
    by_cutdir: dict[str | None, list[str]] = {}
    for target in files:
        by_cutdir.setdefault(_confcutdir_for(target, rules), []).append(target)
    groups: list[tuple[str | None, tuple[str, ...]]] = []
    for cutdir in sorted(by_cutdir, key=lambda item: (item is not None, item or "")):
        for group in conftest_groups(root, by_cutdir[cutdir]):
            groups.append((cutdir, group))
    return groups


def _with_confcutdir(runner: Sequence[str], confcutdir: str | None) -> list[str]:
    if confcutdir is None:
        return list(runner)
    argv: list[str] = []
    index = 0
    while index < len(runner):
        token = runner[index]
        if token.startswith("--confcutdir="):
            index += 1
            continue
        if token == "--confcutdir":
            index += 2
            continue
        argv.append(token)
        index += 1
    try:
        insert_at = argv.index("{tests}")
    except ValueError as error:
        raise ValueError("runner must include {tests}") from error
    argv.insert(insert_at, f"--confcutdir={confcutdir}")
    return argv


def _junit_failures(path: Path, files: Sequence[str] = ()) -> tuple[str, ...]:
    if not path.is_file() or path.stat().st_size == 0:
        return ()
    try:
        document = ElementTree.parse(path)
    except ElementTree.ParseError as error:
        raise ValueError(f"pytest junit report {path} is not valid XML: {error}") from error
    failed: list[str] = []
    for case in document.getroot().iter("testcase"):
        if case.find("failure") is None and case.find("error") is None:
            continue
        classname = case.get("classname") or ""
        name = case.get("name") or ""
        failed.append(_node_id(classname, name, files))
    return tuple(failed)


def _node_id(classname: str, name: str, files: Sequence[str]) -> str:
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


def _failed_ids(stdout: str, stderr: str) -> tuple[str, ...]:
    text = "\n".join(part for part in (stdout, stderr) if part)
    return tuple(pytest_output.parse_failing_node_ids(text))


def _node_file(node: str, cwd: Path, pytest_root: Path) -> tuple[Path, str]:
    path, separator, name = node.partition("::")
    local = cwd / path
    reported = local if local.is_file() else pytest_root / path
    return Path(os.path.abspath(reported)), separator + name


def _invocation_dir(command: str, cwd: Path) -> Path:
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        while lexer.get_token() == "cd":
            directory = lexer.get_token()
            if directory is None or lexer.get_token() != "&&":
                break
            cwd = cwd / directory
    except ValueError:
        # The shell reports malformed commands through the command result.
        pass
    return Path(os.path.abspath(cwd))


def _aggregate_failed_tests(
    parsed: Sequence[tuple[Path, Path, tuple[str, ...]]], cwd: Path
) -> tuple[tuple[str, ...], Path]:
    if not parsed:
        return (), cwd
    if len(parsed) == 1:
        invocation_dir, reported_root, tests = parsed[0]
        return tests, reported_root if invocation_dir == cwd else invocation_dir

    failed_tests: dict[str, None] = {}
    for invocation_dir, reported_root, tests in parsed:
        # Pytest renders short-summary paths relative to its invocation directory.
        fallback = reported_root if invocation_dir == cwd else invocation_dir
        for node in tests:
            file, suffix = _node_file(node, invocation_dir, fallback)
            reported = f"{Path(os.path.relpath(file, cwd)).as_posix()}{suffix}"
            failed_tests[reported] = None
    return tuple(failed_tests), cwd


def _output_tail(stdout: str, stderr: str) -> str:
    lines = [
        line.rstrip() for part in (stdout, stderr) for line in part.splitlines() if line.strip()
    ]
    return "\n".join(lines[-_TAIL_LINES:])


def _failure_summary(prefix: str, failed_tests: Sequence[str], output_tail: str) -> str:
    parts = [prefix]
    if failed_tests:
        shown = failed_tests[:_SUMMARY_IDS]
        listed = ", ".join(shown)
        hidden = len(failed_tests) - len(shown)
        if hidden:
            listed = f"{listed}, and {hidden} more"
        parts.append("failed: " + listed)
    if output_tail:
        parts.append(output_tail)
    return "; ".join(parts)


def _under_test_root(path: str, roots: Sequence[str]) -> bool:
    pure = PurePosixPath(path)
    return any(pure.is_relative_to(root) for root in roots)


def _fixture_tests(
    path: str,
    roots: Sequence[str],
    tracked: Sequence[str],
    batches: Sequence[Sequence[str]],
    excluded_dirs: Sequence[str],
) -> tuple[str, ...]:
    """Return tests that should run when an unmapped non-Python file under a test root changes."""
    if path.endswith(".py") or not _under_test_root(path, roots):
        return ()
    candidates = tuple(
        item
        for item in tracked
        if is_test_module(item, roots) and not _excluded_test_dir(item, excluded_dirs)
    )
    directory = PurePosixPath(path).parent
    local = tuple(item for item in candidates if PurePosixPath(item).parent == directory)
    if local:
        return local
    scope = _batch_scope(path, batches)
    if scope is None:
        return candidates
    target, ignores = scope
    return tuple(
        item
        for item in candidates
        if (item == target or item.startswith(f"{target}/"))
        and not any(item == ignore or item.startswith(f"{ignore}/") for ignore in ignores)
    )


def _batch_scope(path: str, batches: Sequence[Sequence[str]]) -> tuple[str, tuple[str, ...]] | None:
    best: tuple[int, str, tuple[str, ...]] | None = None
    for batch in batches:
        targets: list[str] = []
        ignores: list[str] = []
        index = 0
        while index < len(batch):
            token = batch[index]
            if token == "--ignore" and index + 1 < len(batch):
                ignores.append(batch[index + 1].rstrip("/"))
                index += 2
                continue
            if token.startswith("--ignore="):
                ignores.append(token.split("=", 1)[1].rstrip("/"))
            elif not token.startswith("-"):
                targets.append(token.rstrip("/"))
            index += 1
        for target in targets:
            if path != target and not path.startswith(f"{target}/"):
                continue
            if any(path == ignore or path.startswith(f"{ignore}/") for ignore in ignores):
                continue
            if best is None or len(target) > best[0]:
                best = (len(target), target, tuple(ignores))
    if best is None:
        return None
    return best[1], best[2]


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
