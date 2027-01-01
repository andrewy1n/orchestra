"""Task-close check that runs the tests covering the task diff."""

from __future__ import annotations

import fnmatch
import os
import re
import tempfile
import xml.etree.ElementTree as ElementTree
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from orchestra.canon.types import JsonObject, JsonValue
from orchestra.canon.workspace import Access, Workspace, data_dir
from orchestra.config.project_config import ProjectConfig
from orchestra.tools import Git, ToolError, pinned_code, pytest_output, run_subprocess
from orchestra.tuner.evidence.digests import POLICY_FILES, definition_digest
from orchestra.tuner.meta.diff import ChangedFile, changed_files
from orchestra.tuner.meta.output import outcome
from orchestra.tuner.meta.paths import matches_any
from orchestra.tuner.meta.runner import conftest_groups, meta_runner
from orchestra.tuner.meta.testroots import is_test_module, no_recurse_dirs, test_roots
from orchestra.tuner.plugins.api import EarlierResult, PluginContext
from orchestra.tuner.plugins.technique import TechniqueResult
from orchestra.tuner.selection.coverage_map import (
    MAP_FILENAME,
    CoverageMap,
    CoverageMapError,
    can_load_tests,
    read_coverage_map,
)
from orchestra.tuner.selection.python_imports import importable_names, importers_by_name
from orchestra.tuner.selection.settings import (
    PLUGIN_ID,
    always_patterns,
    base_branch,
    full_suite_checks,
    max_map_age_days,
    pytest_batches,
    source_roots,
    suite_wide_patterns,
    validate,
)

_SECONDS_PER_DAY = 86400
_TAIL_LINES = 40
_SUMMARY_IDS = 10
_COLLECTION_ERROR = re.compile(r"^ERROR (\S+\.py)\b", re.MULTILINE)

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
            "suite_wide": _json_strings(suite_wide_patterns(config)),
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
        for key in ("files", "failed_files", "not_run_files"):
            if key != "files" and key not in result.output:
                continue
            if _strings_in(result.output, key) is None:
                raise ValueError(f"test-impacted output {key} must list test files")

    def run(self, config: ProjectConfig, context: PluginContext) -> TechniqueResult:
        chosen = _choose(config, context, self._map_path or coverage_map_path(context.root))
        return _run_selected(config, context, self._run or run_argv, chosen)


@dataclass(frozen=True)
class ReducedCase:
    """A changed path that selected tests by a rule other than its own map entry."""

    path: str
    reason: str
    tests: int


@dataclass(frozen=True)
class Selection:
    files: tuple[str, ...]
    reduced: tuple[ReducedCase, ...] = ()


@dataclass(frozen=True)
class _Plan:
    selection: Selection
    merge_base: str
    definition: str
    earlier: EarlierResult | None = None


def _choose(config: ProjectConfig, context: PluginContext, map_path: Path) -> _Plan:
    root = context.root
    phase_branch = context.base_revision
    head = context.phase_head
    git = Git(root)
    task_changes = changed_files(root, phase_branch, head)
    base = base_branch(config)
    base_tip = _resolve_base(root, base)
    coverage = read_coverage_map(map_path)
    phase_changes = _phase_changes(root, phase_branch, base)
    _require_fresh(root, map_path, coverage, base, base_tip, max_map_age_days(config))
    merge_base = git.merge_base(phase_branch, head)
    definition = definition_digest(root, config.checks.get(PLUGIN_ID), head)
    earlier, carried = _usable_earlier(context.earlier_result, git, head, merge_base, definition)
    tracked = git.tracked_paths(head)
    selection = choose_tests(
        coverage,
        task_changes if earlier is None else changed_files(root, earlier.revision, head),
        phase_changes if earlier is None else (*task_changes, *phase_changes),
        test_roots(root, head),
        always_patterns(config),
        tracked,
        source_roots=source_roots(config),
        batches=pytest_batches(config),
        root=root,
        head=head,
        excluded_dirs=no_recurse_dirs(root, head),
        suite_wide=suite_wide_patterns(config),
        since_earlier=earlier is not None,
    )
    files = {*selection.files, *set(carried).intersection(tracked)}
    return _Plan(
        Selection(tuple(sorted(files)), selection.reduced), merge_base, definition, earlier
    )


def _usable_earlier(
    earlier: EarlierResult | None, git: Git, head: str, merge_base: str, definition: str
) -> tuple[EarlierResult | None, tuple[str, ...]]:
    """Return the earlier result to start from, and the files that it left to run."""
    if earlier is None:
        return None, ()
    output = earlier.output
    failed = _strings_in(output, "failed_files")
    not_run = _strings_in(output, "not_run_files")
    if (
        failed is None
        or not_run is None
        or output.get("merge_base") != merge_base
        or output.get("definition_digest") != definition
        or not git.is_ancestor(earlier.revision, head)
    ):
        return None, ()
    return earlier, (*failed, *not_run)


def _strings_in(output: JsonObject, key: str) -> tuple[str, ...] | None:
    value = output.get(key)
    if not isinstance(value, list):
        return None
    found = tuple(item for item in value if isinstance(item, str))
    return found if len(found) == len(value) else None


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
    changes: Sequence[ChangedFile],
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
    suite_wide: Sequence[str] = (),
    since_earlier: bool = False,
) -> Selection:
    """Return the sorted test files to run and the changed paths with a reduced selection.

    With `since_earlier`, `changes` starts at an earlier result. The map is older than the
    phase, so the phase files that load a changed file select their tests again, and all
    phase tests run when a change can affect a test.
    """
    present = frozenset(tracked)
    phase_tests = frozenset(
        change.path
        for change in phase_changes
        if change.status != "D" and change.path in present and is_test_module(change.path, roots)
    )
    chooser = _Chooser(
        coverage=coverage,
        roots=roots,
        tracked=tracked,
        present=present,
        source_roots=source_roots,
        batches=batches,
        root=root,
        head=head,
        excluded_dirs=excluded_dirs,
        suite_wide=suite_wide,
        added=frozenset(
            change.path for change in (*changes, *phase_changes) if change.status == "A"
        ),
        named_only=phase_tests if since_earlier else frozenset(),
    )
    loaded = tuple(
        change.path
        for change in changes
        if not is_test_module(change.path, roots)
        and (can_load_tests(change.path, source_roots) or _under_test_root(change.path, roots))
    )
    affects_phase_tests = not since_earlier or bool(loaded)
    if since_earlier:
        changes = (*changes, *chooser.dependent_changes(loaded, changes, phase_changes))
    selected: set[str] = set(phase_tests) if affects_phase_tests else set()
    reduced: list[ReducedCase] = []
    for change in changes:
        if change.status != "D" and change.path not in present:
            continue
        if is_test_module(change.path, roots):
            if change.status != "D":
                selected.add(change.path)
            continue
        found, reason = chooser.choose(change)
        selected.update(found)
        if reason is not None or not found:
            reduced.append(ReducedCase(change.path, reason or "no-test", len(found)))
    for path in tracked:
        if matches_any(path, patterns) and is_test_module(path, roots):
            selected.add(path)
    return Selection(tuple(sorted(selected)), tuple(reduced))


@dataclass(frozen=True)
class _Chooser:
    coverage: CoverageMap
    roots: Sequence[str]
    tracked: Sequence[str]
    present: frozenset[str]
    source_roots: Sequence[str]
    batches: Sequence[Sequence[str]]
    root: Path | None
    head: str
    excluded_dirs: Sequence[str]
    suite_wide: Sequence[str]
    added: frozenset[str]
    named_only: frozenset[str]

    def choose(self, change: ChangedFile) -> tuple[set[str], str | None]:
        """Return the tests for one changed file, and why the choice is reduced."""
        found, reason = self._by_rule(change)
        if self.named_only:
            found |= self.named_only.intersection(self._covering(change.path))
        return found, reason

    def dependent_changes(
        self,
        paths: Sequence[str],
        changes: Sequence[ChangedFile],
        phase_changes: Sequence[ChangedFile],
    ) -> tuple[ChangedFile, ...]:
        """Phase changes that load one of `paths`, directly or through other files."""
        dependents = self._dependents(paths)
        seen = {change.path for change in changes}
        found = {
            change.path: change
            for change in phase_changes
            if change.path in dependents and change.path not in seen
        }
        return tuple(found.values())

    def _dependents(self, paths: Sequence[str]) -> set[str]:
        if self.root is None or not self.head or not paths:
            return set()
        importers = importers_by_name(Git(self.root), self.head)
        seen = set(paths)
        frontier = list(paths)
        while frontier:
            readers: set[str] = set()
            needles: set[str] = set()
            for path in frontier:
                if path.endswith(".py"):
                    for name in importable_names(path):
                        readers.update(importers.get(name, ()))
                    module = path[:-3].replace("/", ".")
                    needles.update(item for item in (path, module) if "." in item)
                else:
                    needles.update((path, PurePosixPath(path).name))
            readers.update(_readers(self.root, self.head, sorted(needles)))
            frontier = [
                reader
                for reader in readers - seen
                if not is_test_module(reader, self.roots)
                and (
                    can_load_tests(reader, self.source_roots)
                    or _under_test_root(reader, self.roots)
                )
            ]
            seen.update(frontier)
        return seen.difference(paths)

    def _by_rule(self, change: ChangedFile) -> tuple[set[str], str | None]:
        path = change.path
        pure = PurePosixPath(path)
        if path in POLICY_FILES or pure.name == "conftest.py":
            parent = pure.parent.as_posix()
            if (
                path in POLICY_FILES
                or parent == "."
                or any(fnmatch.fnmatch(parent, root) for root in self.roots)
            ):
                wide = {item for item in self._test_files() if matches_any(item, self.suite_wide)}
                return wide, "suite-wide-change"
            below = {
                item for item in self._test_files() if PurePosixPath(item).is_relative_to(parent)
            }
            return below, "conftest-change"
        entry = self.coverage.entries.get(path, ())
        mapped = self.present.intersection(entry)
        if not entry and not path.endswith(".py") and _under_test_root(path, self.roots):
            return self._data_tests(path), "unmapped-fixture"
        loads = can_load_tests(path, self.source_roots)
        found = set(mapped)
        deleted_entry = change.status == "D" and bool(entry)
        if deleted_entry or (loads and (change.status in ("A", "D") or not mapped)):
            found |= self._covering(path)
        if loads and not found:
            found = self._nearby_tests(path)
        if len(mapped) < len(set(entry)):
            return found, "retired-test-path"
        return found, "unmapped-path" if loads and not mapped else None

    def _test_files(self) -> tuple[str, ...]:
        return tuple(
            item
            for item in self.tracked
            if is_test_module(item, self.roots) and not _excluded_test_dir(item, self.excluded_dirs)
        )

    def _covering(self, path: str) -> set[str]:
        """Tests that name `path` or cover a file that names it, also through added files."""
        if self.root is None or not self.head:
            return set()
        found: set[str] = set()
        queue = [path]
        seen = {path}
        while queue:
            current = queue.pop()
            for reader in _readers(self.root, self.head, _names(current), current):
                if is_test_module(reader, self.roots):
                    found.add(reader)
                    continue
                found.update(self.coverage.entries.get(reader, ()))
                if reader in self.added and reader not in seen:
                    seen.add(reader)
                    queue.append(reader)
        return found & self.present

    def _nearby_tests(self, path: str) -> set[str]:
        """Tests of the mapped files in the nearest parent directory inside the source root."""
        pure = PurePosixPath(path)
        tops = [PurePosixPath(item) for item in self.source_roots if pure.is_relative_to(item)]
        if not tops:
            return set()
        top = max(tops, key=lambda item: len(item.parts))
        for directory in pure.parents:
            if not directory.is_relative_to(top):
                break
            found = self.present.intersection(
                test
                for source, tests in self.coverage.entries.items()
                if PurePosixPath(source).parent == directory
                and PurePosixPath(source).name != "__init__.py"
                for test in tests
            )
            if found:
                return set(found)
        return set()

    def _data_tests(self, path: str) -> set[str]:
        candidates = self._test_files()
        directory = PurePosixPath(path).parent
        local = {item for item in candidates if PurePosixPath(item).parent == directory}
        if local:
            return local
        scope = _batch_scope(path, self.batches)
        if scope is not None:
            target, ignores = scope
            return {
                item
                for item in candidates
                if (item == target or item.startswith(f"{target}/"))
                and not any(item == skip or item.startswith(f"{skip}/") for skip in ignores)
            }
        if self.root is None or not self.head:
            return set()
        needles = [path, PurePosixPath(path).name]
        if directory.as_posix() not in (".", *self.roots):
            needles.append(directory.as_posix())
        return set(candidates).intersection(_readers(self.root, self.head, needles, path))


def _names(path: str) -> list[str]:
    needles = [path]
    if path.endswith(".py"):
        module = path[:-3].replace("/", ".")
        needles.append(module)
        package, _, last = module.rpartition(".")
        if last == "__init__" and "." in package:
            needles.append(package)
    return needles


def _readers(root: Path, head: str, needles: Sequence[str], path: str = "") -> tuple[str, ...]:
    if not needles:
        return ()
    patterns = [argument for needle in needles for argument in ("-e", needle)]
    args = ("grep", "-l", "-z", "-F", *patterns, head)
    git = Git(root)
    result = git.run(*args)
    if result.returncode == 1:
        return ()
    if result.returncode != 0:
        git.text(*args)
    prefix = f"{head}:"
    found: set[str] = set()
    for line in result.stdout.split("\0"):
        name = line[len(prefix) :] if line.startswith(prefix) else line
        if name and name != path:
            found.add(name)
    return tuple(sorted(found))


def _run_selected(
    config: ProjectConfig,
    context: PluginContext,
    runner: Runner,
    plan: _Plan,
) -> TechniqueResult:
    files = plan.selection.files
    reduced = plan.selection.reduced
    cases: list[JsonValue] = [
        {"path": case.path, "reason": case.reason, "tests": case.tests} for case in reduced
    ]
    payload: JsonObject = {
        "files": _json_strings(files),
        "reduced": cases,
        "merge_base": plan.merge_base,
        "definition_digest": plan.definition,
        "failed_files": [],
        "not_run_files": [],
    }
    if plan.earlier is not None:
        payload["earlier"] = {
            "revision": plan.earlier.revision,
            "check_run": plan.earlier.record_id,
        }
    note = _reduced_note(config, reduced)
    if not files:
        return outcome("pass", PLUGIN_ID, context, f"no impacted tests{note}", payload)
    base_runner = _with_auto(meta_runner(config))
    groups = _selected_groups(context.root, pytest_batches(config), files)
    failed: RunResult | None = None
    failed_tests: tuple[str, ...] = ()
    pytest_root = context.root
    ran_groups: list[JsonValue] = []
    for index, (confcutdir, group) in enumerate(groups):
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
            payload["failed_files"] = _json_strings(
                _failed_files(group, result, (*reported, *junit_ids))
            )
            payload["not_run_files"] = _json_strings(
                tuple(item for _, later in groups[index + 1 :] for item in later)
            )
            break
    payload["groups"] = ran_groups
    if failed is None:
        payload["exit_code"] = 0
        return outcome(
            "pass",
            PLUGIN_ID,
            context,
            f"selected: {len(files)} impacted test file(s){note}",
            payload,
        )
    output_tail = _output_tail(failed.stdout, failed.stderr)
    payload["exit_code"] = failed.code
    payload["failed_tests"] = _json_strings(failed_tests)
    payload["pytest_rootdir"] = str(pytest_root)
    payload["output_tail"] = output_tail
    summary = _failure_summary(
        f"selected: impacted tests exited {failed.code}{note}",
        failed_tests,
        output_tail,
    )
    return outcome("fail", PLUGIN_ID, context, summary, payload)


def _reduced_note(config: ProjectConfig, reduced: Sequence[ReducedCase]) -> str:
    if not reduced:
        return ""
    place = "CI" if config.verification.full_suite == "ci" else "phase verification"
    note = f", reduced selection for {len(reduced)} changed path(s), full suite in {place}"
    uncovered = [case.path for case in reduced if not case.tests]
    if uncovered:
        note += f", not covered: {_listed(uncovered)}"
    return note


def _listed(items: Sequence[str]) -> str:
    shown = ", ".join(items[:_SUMMARY_IDS])
    hidden = len(items) - _SUMMARY_IDS
    return f"{shown}, and {hidden} more" if hidden > 0 else shown


def _failed_files(
    group: Sequence[str], result: RunResult, node_ids: Sequence[str]
) -> tuple[str, ...]:
    """Return the files of a failed group to run again: all of them when unsure."""
    if result.code != 1:
        return tuple(group)
    names = [*node_ids, *_COLLECTION_ERROR.findall(f"{result.stdout}\n{result.stderr}")]
    matched: set[str] = set()
    for name in names:
        found = {item for item in group if _names_file(name, item)}
        if not found:
            return tuple(group)
        matched |= found
    return tuple(sorted(matched)) or tuple(group)


def _names_file(node: str, path: str) -> bool:
    head = node.split("::", 1)[0]
    module = path.removesuffix(".py").replace("/", ".")
    return path == head or path.endswith(f"/{head}") or f"{head}.".startswith(f"{module}.")


def _excluded_test_dir(path: str, patterns: Sequence[str]) -> bool:
    return any(
        fnmatch.fnmatch(parent.name, pattern) or fnmatch.fnmatch(parent.as_posix(), pattern)
        for parent in PurePosixPath(path).parents[:-1]
        for pattern in patterns
    )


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


def _output_tail(stdout: str, stderr: str) -> str:
    lines = [
        line.rstrip() for part in (stdout, stderr) for line in part.splitlines() if line.strip()
    ]
    return "\n".join(lines[-_TAIL_LINES:])


def _failure_summary(prefix: str, failed_tests: Sequence[str], output_tail: str) -> str:
    parts = [prefix]
    if failed_tests:
        parts.append("failed: " + _listed(failed_tests))
    if output_tail:
        parts.append(output_tail)
    return "; ".join(parts)


def _under_test_root(path: str, roots: Sequence[str]) -> bool:
    pure = PurePosixPath(path)
    return any(pure.is_relative_to(root) for root in roots)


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
