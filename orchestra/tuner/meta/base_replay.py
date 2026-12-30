"""M3: replay the new and changed tests against the merge-base."""

from __future__ import annotations

import time
from pathlib import Path

from orchestra.canon.types import JsonObject
from orchestra.config.project_config import ProjectConfig
from orchestra.tools import Git
from orchestra.tuner.meta.advisory import require_advisory
from orchestra.tuner.meta.changed_tests import (
    WHOLE_FILE,
    ChangedScope,
    qualified_name,
    touched_ranges,
    touched_tests,
)
from orchestra.tuner.meta.diff import changed_files, hunks
from orchestra.tuner.meta.frontend import UNSUPPORTED_SURFACE, has_frontend_change
from orchestra.tuner.meta.output import outcome, require_calibration
from orchestra.tuner.meta.runner import meta_runner
from orchestra.tuner.meta.testroots import is_test_module, test_roots
from orchestra.tuner.meta.worktree import base_worktree
from orchestra.tuner.plugins.api import PluginContext
from orchestra.tuner.plugins.runner import FileRun, run_file_cases
from orchestra.tuner.plugins.technique import TechniqueResult, Verdict

# Schema migrations replay dozens of test files; 120 seconds timed out.
REPLAY_TIMEOUT_SECONDS = 840.0

ASSERTION_FAILED = "assertion_failed_on_base"
ERROR = "error_on_base"
PASSED = "passed_on_base"
_CLASSES = (ASSERTION_FAILED, ERROR, PASSED)
_CLASS_BY_OUTCOME = {
    "assertion_failed": ASSERTION_FAILED,
    "errored": ERROR,
    "passed": PASSED,
}


class BaseReplayPlugin:
    plugin_id: str = "meta-base-replay"
    requires_calibration: bool = True

    def __init__(self, timeout: float = REPLAY_TIMEOUT_SECONDS) -> None:
        self._timeout: float = timeout

    def validate_config(self, config: ProjectConfig) -> None:
        meta_runner(config)
        require_advisory(config, self.plugin_id)

    def execution_definition(self, config: ProjectConfig) -> JsonObject:
        return {"runner_argv": list(meta_runner(config)), "timeout_seconds": self._timeout}

    def run(self, config: ProjectConfig, context: PluginContext) -> TechniqueResult:
        require_calibration(context)
        runner = meta_runner(config)
        roots = test_roots(context.root, context.phase_head)
        all_files = changed_files(context.root, context.base_revision, context.phase_head)
        changes = [
            item
            for item in all_files
            if item.status in ("A", "M") and is_test_module(item.path, roots)
        ]
        files = tuple(item.path for item in changes)
        if not files:
            if has_frontend_change(all_files):
                return self._outcome("skip", context, UNSUPPORTED_SURFACE, [], {}, [], False)
            return self._outcome("pass", context, "no test diff", [], {}, [], False)
        classes: dict[str, str] = {}
        unrun: list[str] = []
        failed: list[str] = []
        timed_out = False
        with base_worktree(context.root, context.base_revision, context.phase_head) as tree:
            _overlay(context, tree, files)
            scopes = _scopes(context, [item.path for item in changes if item.status == "M"])
            deadline = time.monotonic() + self._timeout
            for path in files:
                remaining = deadline - time.monotonic()
                run = (
                    run_file_cases(tree, path, runner, remaining)
                    if remaining > 0
                    else FileRun({}, report_written=False, timed_out=True)
                )
                timed_out = timed_out or run.timed_out
                if run.timed_out or not run.report_written:
                    failed.append(path)
                    classes[path] = ERROR
                    continue
                for node_id, raw in run.outcomes.items():
                    if not _in_scope(node_id, path, scopes.get(path, WHOLE_FILE)):
                        continue
                    if raw in _CLASS_BY_OUTCOME:
                        classes[node_id] = _CLASS_BY_OUTCOME[raw]
                    else:
                        unrun.append(node_id)
        return self._verdict(context, files, classes, sorted(unrun), failed, timed_out)

    def validate_result(self, result: TechniqueResult) -> None:
        tests = result.output.get("tests")
        if not isinstance(tests, dict) or any(value not in _CLASSES for value in tests.values()):
            raise ValueError("meta-base-replay output must map test ids to base classes")
        passed = result.output.get("passed_on_base")
        if not isinstance(passed, list):
            raise ValueError("meta-base-replay output must list the tests that passed on base")

    def _verdict(
        self,
        context: PluginContext,
        files: tuple[str, ...],
        classes: dict[str, str],
        unrun: list[str],
        failed: list[str],
        timed_out: bool,
    ) -> TechniqueResult:
        tests = dict(sorted(classes.items()))
        passed = [node for node, value in tests.items() if value == PASSED]
        if failed:
            reason = "timed out" if timed_out else "runner produced no report"
            return self._outcome(
                "error", context, f"base replay {reason}", list(files), tests, unrun, timed_out
            )
        judged = list(tests.values())
        if not judged:
            return self._outcome(
                "fail" if context.kind == "repair" else "pass",
                context,
                "no runnable tests in the test diff",
                list(files),
                tests,
                unrun,
                False,
            )
        if context.kind == "repair":
            bad = len(passed) == len(judged)
            note = "every new or changed test passed on base"
        elif context.domain == "refactor":
            bad = len(passed) < len(judged)
            note = "a new or changed test did not pass on base"
        else:
            bad = bool(passed)
            note = "a new or changed test passed on base"
        summary = note if bad else f"{len(passed)} of {len(judged)} tests passed on base"
        return self._outcome(
            "fail" if bad else "pass", context, summary, list(files), tests, unrun, False
        )

    def _outcome(
        self,
        verdict: Verdict,
        context: PluginContext,
        summary: str,
        files: list[str],
        tests: dict[str, str],
        unrun: list[str],
        timed_out: bool,
    ) -> TechniqueResult:
        payload: JsonObject = {
            "files": list(files),
            "tests": dict(tests),
            "passed_on_base": [node for node, value in tests.items() if value == PASSED],
            "not_run": list(unrun),
            "timed_out": timed_out,
        }
        return outcome(verdict, self.plugin_id, context, summary, payload)


def _overlay(context: PluginContext, tree: Path, files: tuple[str, ...]) -> None:
    git = Git(context.root)
    for path in files:
        data = git.show_bytes(context.phase_head, path)
        if data is None:
            raise ValueError(f"{path} is missing at {context.phase_head}")
        target = tree / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def _scopes(context: PluginContext, modified: list[str]) -> dict[str, ChangedScope]:
    if not modified:
        return {}
    git = Git(context.root)
    found = hunks(context.root, context.base_revision, context.phase_head, modified)
    scopes: dict[str, ChangedScope] = {}
    for path in modified:
        source = git.show_bytes(context.phase_head, path)
        ranges = touched_ranges(hunk for hunk in found if hunk.path == path)
        scopes[path] = WHOLE_FILE if source is None else touched_tests(source, ranges)
    return scopes


def _in_scope(node_id: str, path: str, scope: ChangedScope) -> bool:
    if node_id == path:
        return True
    name = qualified_name(node_id, path)
    return name is None or scope.covers(name)
