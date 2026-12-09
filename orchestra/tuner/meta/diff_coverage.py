"""Branch coverage of the lines a branch adds to non-test Python files."""

from __future__ import annotations

import ast
import json
import os
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import ClassVar

from orchestra.canon.project_config import ProjectConfig
from orchestra.canon.types import JsonObject, JsonValue
from orchestra.tools import CliTool, Git, RunFn, RunTimeout, ToolError, run_subprocess
from orchestra.tools.errors import ToolNotFoundError, ToolTimeoutError
from orchestra.tuner.meta.diff import ChangedFile, added_lines, changed_files
from orchestra.tuner.meta.output import outcome
from orchestra.tuner.plugins.api import PluginContext
from orchestra.tuner.plugins.technique import TechniqueResult, Verdict

PLUGIN_ID = "meta-diff-coverage"
TIMEOUT_SECONDS = 120.0

Arc = tuple[int, int]

_STRIPPED_ENV = ("PYTHONPATH", "PYTEST_ADDOPTS")
_STRIPPED_ENV_PREFIX = "COVERAGE_"
_STDERR_TAIL = 400


@dataclass(frozen=True)
class FileCoverage:
    executed_lines: frozenset[int]
    missing_lines: frozenset[int]
    executed_arcs: frozenset[Arc]
    missing_branches: frozenset[Arc]


@dataclass(frozen=True)
class Uncovered:
    path: str
    line: int
    kind: str

    def to_json(self) -> JsonObject:
        return {"location": f"{self.path}:{self.line}", "kind": self.kind}


@dataclass(frozen=True)
class ChangedCoverage:
    executed_branches: int
    total_changed_branches: int
    changed_lines: int
    executed_lines: int
    uncovered: tuple[Uncovered, ...]


@dataclass(frozen=True)
class Stop:
    verdict: Verdict
    reason: str


@dataclass(frozen=True)
class Source:
    tree: ast.Module
    added_executable: frozenset[int]


@dataclass(frozen=True)
class _Command:
    returncode: int
    stdout: str
    stderr: str


class _Interpreter(CliTool):
    executable: ClassVar[str] = "python"

    def invoke(self, argv: Sequence[str]) -> _Command:
        try:
            result = self._run(
                argv,
                cwd=self._cwd,
                input=None,
                timeout=self._timeout,
                capture_output=True,
                text=True,
                check=False,
                env=self._env,
            )
        except OSError as error:
            raise ToolNotFoundError(f"cannot run {argv[0]}: {error}", argv, None, "") from error
        except RunTimeout as error:
            raise ToolTimeoutError(
                f"{argv[0]} timed out after {self._timeout}s", argv, None, ""
            ) from error
        return _Command(result.returncode, result.stdout, result.stderr)


def executable_lines(tree: ast.Module) -> frozenset[int]:
    lines: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.stmt) and not _is_docstring(node):
            lines.add(node.lineno)
    return frozenset(lines)


def changed_branch_coverage(
    path: str,
    tree: ast.Module,
    coverage: FileCoverage,
    added_executable: frozenset[int],
) -> ChangedCoverage:
    executed_arcs = sorted(arc for arc in coverage.executed_arcs if arc[0] in added_executable)
    missing_arcs = sorted(arc for arc in coverage.missing_branches if arc[0] in added_executable)
    statements = _statements(tree)
    context = _line_contexts(tree)
    found: set[Uncovered] = set()
    covered_targets: set[int] = set()
    for source, target in missing_arcs:
        found.add(Uncovered(path, source, _branch_kind(statements.get(source), target)))
        covered_targets.add(target)
    for line in added_executable & coverage.missing_lines:
        if line not in covered_targets:
            found.add(Uncovered(path, line, context.get(line, "line")))
    return ChangedCoverage(
        executed_branches=len(executed_arcs),
        total_changed_branches=len(executed_arcs) + len(missing_arcs),
        changed_lines=len(added_executable),
        executed_lines=len(added_executable & coverage.executed_lines),
        uncovered=tuple(sorted(found, key=lambda item: (item.line, item.kind))),
    )


class DiffCoveragePlugin:
    plugin_id: str = PLUGIN_ID

    def __init__(self, *, run: RunFn = run_subprocess) -> None:
        self._run: RunFn = run

    def validate_config(self, config: ProjectConfig) -> None:
        value = config.verify_config.get(PLUGIN_ID, {}).get("coverage_json")
        if value is not None and not isinstance(value, str):
            raise ValueError(f"[verify.{PLUGIN_ID}].coverage_json must be a string path")

    def execution_definition(self, config: ProjectConfig) -> JsonObject:
        return {
            "runner_argv": list(config.runner),
            "coverage_json": config.verify_config.get(PLUGIN_ID, {}).get("coverage_json"),
            "timeout_seconds": TIMEOUT_SECONDS,
        }

    def run(self, config: ProjectConfig, context: PluginContext) -> TechniqueResult:
        try:
            return self._evaluate(config, context)
        except (ToolError, ValueError, OSError) as error:
            return _result("error", context, f"coverage could not be measured: {error}")

    def validate_result(self, result: TechniqueResult) -> None:
        uncovered = result.output.get("uncovered", [])
        if not isinstance(uncovered, list):
            raise ValueError("meta-diff-coverage output must list uncovered entries")
        if result.verdict == "fail" and not uncovered:
            raise ValueError("meta-diff-coverage fails only with uncovered entries")

    def _evaluate(self, config: ProjectConfig, context: PluginContext) -> TechniqueResult:
        changes = changed_files(context.root, context.base_revision, context.phase_head)
        sources = changed_sources(context, changes)
        if not sources:
            return _result("pass", context, "no changed executable source lines")
        files = _supplied_coverage(config, context)
        if files is None:
            measured = self.measure(config, context, changes, sorted(sources))
            if isinstance(measured, Stop):
                return _result(measured.verdict, context, measured.reason)
            files = measured
        executed = total = 0
        uncovered: list[Uncovered] = []
        for path, source in sorted(sources.items()):
            coverage = files.get(path) or _unmeasured(source)
            report = changed_branch_coverage(path, source.tree, coverage, source.added_executable)
            executed += report.executed_branches
            total += report.total_changed_branches
            uncovered.extend(report.uncovered)
        summary = f"{executed}/{total} changed branches executed, {len(uncovered)} uncovered"
        return _result(
            "fail" if uncovered else "pass",
            context,
            summary,
            executed_branches=executed,
            total_changed_branches=total,
            uncovered=[item.to_json() for item in uncovered],
        )

    def measure(
        self,
        config: ProjectConfig,
        context: PluginContext,
        changes: Sequence[ChangedFile],
        source_paths: Sequence[str],
        timeout: float = TIMEOUT_SECONDS,
    ) -> dict[str, FileCoverage] | Stop:
        runner = list(config.runner)
        if not runner:
            return Stop("skip", "no test runner is configured")
        if "-m" not in runner:
            return Stop("skip", "the configured runner does not start a python module")
        split = runner.index("-m")
        prefix = runner[:split]
        targets = select_test_targets(context.root, changes, source_paths)
        if not targets:
            return Stop("skip", "no tests found for the changed surface")
        tool = _Interpreter(context.root, run=self._run, timeout=timeout, env=_child_env())
        probe = tool.invoke([*prefix, "-m", "coverage", "--version"])
        if probe.returncode != 0:
            return Stop("skip", "coverage is not installed for the configured runner")
        with tempfile.TemporaryDirectory(prefix="orchestra-diff-coverage-") as scratch:
            data = Path(scratch) / "coverage.data"
            report = Path(scratch) / "coverage.json"
            command = [
                *prefix,
                "-m",
                "coverage",
                "run",
                "--branch",
                f"--data-file={data}",
                "-m",
                *_expand(runner[split + 1 :], targets, Path(scratch) / "junit.xml"),
            ]
            run = tool.invoke(command)
            if not data.is_file():
                return Stop("error", f"coverage run wrote no data: {_tail(run.stderr)}")
            export = tool.invoke(
                [
                    *prefix,
                    "-m",
                    "coverage",
                    "json",
                    f"--data-file={data}",
                    f"--include={','.join(source_paths)}",
                    "-o",
                    str(report),
                ]
            )
            if export.returncode != 0 or not report.is_file():
                return Stop("error", f"coverage json failed: {_tail(export.stderr)}")
            return parse_coverage_json(report.read_text(encoding="utf-8"), context.root)


def parse_coverage_json(text: str, root: Path) -> dict[str, FileCoverage]:
    document: JsonValue = json.loads(text)
    if not isinstance(document, dict):
        raise ValueError("coverage json must be an object")
    files = document.get("files")
    if not isinstance(files, dict):
        raise ValueError("coverage json has no files object")
    found: dict[str, FileCoverage] = {}
    for name, entry in files.items():
        if not isinstance(entry, dict):
            raise ValueError(f"coverage json entry for {name} must be an object")
        found[_relative(name, root)] = FileCoverage(
            executed_lines=_lines(entry.get("executed_lines")),
            missing_lines=_lines(entry.get("missing_lines")),
            executed_arcs=_arcs(entry.get("executed_branches")),
            missing_branches=_arcs(entry.get("missing_branches")),
        )
    return found


def _result(
    verdict: Verdict,
    context: PluginContext,
    summary: str,
    *,
    executed_branches: int = 0,
    total_changed_branches: int = 0,
    uncovered: list[JsonValue] | None = None,
) -> TechniqueResult:
    return outcome(
        verdict,
        PLUGIN_ID,
        context,
        summary,
        {
            "executed_branches": executed_branches,
            "total_changed_branches": total_changed_branches,
            "uncovered": [] if uncovered is None else uncovered,
        },
    )


def changed_sources(context: PluginContext, changes: Sequence[ChangedFile]) -> dict[str, Source]:
    paths = [
        change.path
        for change in changes
        if change.status in ("A", "M")
        and change.path.endswith(".py")
        and not is_test_path(change.path)
    ]
    if not paths:
        return {}
    added: dict[str, set[int]] = {}
    for line in added_lines(context.root, context.base_revision, context.phase_head, paths):
        added.setdefault(line.path, set()).add(line.line)
    git = Git(context.root)
    sources: dict[str, Source] = {}
    for path in paths:
        shown = git.run("show", f"{context.phase_head}:{path}")
        if shown.returncode != 0:
            raise ToolError(
                f"git show failed for {path}: {shown.stderr.strip()}",
                ["git", "show"],
                shown.returncode,
                shown.stderr,
            )
        try:
            tree = ast.parse(shown.stdout)
        except SyntaxError:
            continue
        changed = executable_lines(tree) & added.get(path, set())
        if changed:
            sources[path] = Source(tree, frozenset(changed))
    return sources


def _supplied_coverage(
    config: ProjectConfig, context: PluginContext
) -> dict[str, FileCoverage] | None:
    value = config.verify_config.get(PLUGIN_ID, {}).get("coverage_json")
    if not isinstance(value, str):
        return None
    path = Path(value)
    if not path.is_absolute():
        path = context.root / path
    return parse_coverage_json(path.read_text(encoding="utf-8"), context.root)


def _unmeasured(source: Source) -> FileCoverage:
    return FileCoverage(
        executed_lines=frozenset(),
        missing_lines=source.added_executable,
        executed_arcs=frozenset(),
        missing_branches=frozenset(),
    )


def select_test_targets(
    root: Path, changes: Sequence[ChangedFile], source_paths: Sequence[str]
) -> list[str]:
    directories: set[str] = set()
    for source in source_paths:
        ancestors = PurePosixPath(source).parents
        for ancestor in ancestors:
            if ancestor == PurePosixPath("."):
                continue
            nested = (ancestor / "tests").as_posix()
            if (root / nested).is_dir():
                directories.add(nested)
            shared = f"tests/{ancestor.name}"
            if (root / shared).is_dir():
                directories.add(shared)
    files = [
        change.path
        for change in changes
        if change.status in ("A", "M")
        and change.path.endswith(".py")
        and is_test_path(change.path)
        and PurePosixPath(change.path).name != "conftest.py"
        and not any(change.path.startswith(f"{directory}/") for directory in directories)
    ]
    return sorted(directories) + sorted(files)


def _expand(runner_tail: Sequence[str], targets: Sequence[str], report: Path) -> list[str]:
    argv: list[str] = []
    for element in runner_tail:
        if element == "{tests}":
            argv.extend(targets)
        else:
            argv.append(element.replace("{report}", str(report)))
    return argv


def _child_env() -> Mapping[str, str]:
    return {
        key: value
        for key, value in os.environ.items()
        if key not in _STRIPPED_ENV and not key.startswith(_STRIPPED_ENV_PREFIX)
    }


def is_test_path(path: str) -> bool:
    pure = PurePosixPath(path)
    name = pure.name
    return (
        name == "conftest.py"
        or name.startswith("test_")
        or name.endswith("_test.py")
        or any(part in ("tests", "test") for part in pure.parts[:-1])
    )


def _is_docstring(node: ast.stmt) -> bool:
    return (
        isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    )


def _statements(tree: ast.Module) -> dict[int, ast.stmt]:
    return {node.lineno: node for node in ast.walk(tree) if isinstance(node, ast.stmt)}


def _line_contexts(tree: ast.Module) -> dict[int, str]:
    contexts: dict[int, str] = {}
    _record_contexts(tree, "line", contexts)
    return contexts


def _record_contexts(node: ast.AST, inherited: str, contexts: dict[int, str]) -> None:
    for child in ast.iter_child_nodes(node):
        context = inherited
        if isinstance(node, ast.ExceptHandler):
            context = "except"
        elif isinstance(node, (ast.If, ast.For, ast.AsyncFor, ast.While)) and child in node.orelse:
            context = "else"
        if isinstance(child, ast.stmt):
            contexts[child.lineno] = context
        _record_contexts(child, context, contexts)


def _branch_kind(node: ast.stmt | None, target: int) -> str:
    if isinstance(node, (ast.For, ast.AsyncFor, ast.While)):
        return "loop"
    if isinstance(node, ast.If):
        first = node.body[0].lineno
        last = node.body[-1].end_lineno or node.body[-1].lineno
        return "if" if first <= target <= last else "else"
    return "line"


def _relative(name: str, root: Path) -> str:
    path = Path(name)
    if path.is_absolute():
        try:
            return path.relative_to(root).as_posix()
        except ValueError:
            return path.as_posix()
    return PurePosixPath(path.as_posix()).as_posix()


def _lines(value: JsonValue | None) -> frozenset[int]:
    if not isinstance(value, list):
        return frozenset()
    return frozenset(item for item in value if isinstance(item, int))


def _arcs(value: JsonValue | None) -> frozenset[Arc]:
    if not isinstance(value, list):
        return frozenset()
    arcs: set[Arc] = set()
    for item in value:
        if isinstance(item, list) and len(item) == 2:
            start, end = item
            if isinstance(start, int) and isinstance(end, int):
                arcs.add((start, end))
    return frozenset(arcs)


def _tail(text: str) -> str:
    return text.strip()[-_STDERR_TAIL:]
