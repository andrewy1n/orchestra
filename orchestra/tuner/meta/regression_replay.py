"""Run the regression test of one repair on the head and on the base, with no store access."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal

from orchestra.tools import Git
from orchestra.tuner.meta.diff import changed_files
from orchestra.tuner.meta.testroots import is_test_file, test_roots
from orchestra.tuner.meta.worktree import base_worktree, detached_worktree
from orchestra.tuner.plugins.runner import CaseRun, run_case

REGRESSION_TIMEOUT_SECONDS = 600.0
OUTPUT_ROOM = 2400

Outcome = Literal[
    "passed",
    "failed",
    "skipped",
    "not-collected",
    "ambiguous",
    "timeout",
    "setup-error",
    "import-error",
]
Reason = Literal[
    "passes-on-base",
    "fails-on-head",
    "not-collected",
    "ambiguous",
    "skipped",
    "timeout",
    "setup-error",
    "import-error",
]

REASON_TEXT: dict[Reason, str] = {
    "passes-on-base": "the test passes on the base, so it does not show the bug",
    "fails-on-head": "the test fails on the head, so the fix does not work",
    "not-collected": "the runner did not collect the test",
    "ambiguous": "the test ID selects more than one case; name the case",
    "skipped": "the test is skipped",
    "timeout": "the run timed out",
    "setup-error": "the run stopped on a setup, teardown or collection error",
    "import-error": "an import failed, so the test shows a missing name and not the bug",
}
_RUN_REASONS: dict[Outcome, Reason] = {
    "not-collected": "not-collected",
    "ambiguous": "ambiguous",
    "skipped": "skipped",
    "timeout": "timeout",
    "setup-error": "setup-error",
    "import-error": "import-error",
}
_IMPORT_ERROR = re.compile(
    r"^(?:E\s+)?(?:[\w.]*\.)?\w*(?:ImportError|ModuleNotFoundError)\b", re.MULTILINE
)


@dataclass(frozen=True)
class RunResult:
    outcome: Outcome
    output: str


@dataclass(frozen=True)
class RegressionReplay:
    test_id: str
    base_commit: str
    head: str
    base: RunResult
    on_head: RunResult
    reason: Reason | None

    @property
    def proved(self) -> bool:
        return self.reason is None

    @property
    def timed_out(self) -> bool:
        return "timeout" in (self.base.outcome, self.on_head.outcome)

    def detail(self) -> str:
        if self.reason is None:
            return "the test fails on the base and passes on the head"
        return REASON_TEXT[self.reason]


def replay_regression(
    root: Path,
    base: str,
    head: str,
    test_id: str,
    runner: Sequence[str],
    *,
    timeout: float = REGRESSION_TIMEOUT_SECONDS,
) -> RegressionReplay:
    """Run ``test_id`` on ``head`` and on the merge-base of ``base`` and ``head``.

    The base run holds the test files of ``head`` and the product code of the base.
    """
    git = Git(root)
    head_commit = git.resolve(head)
    if head_commit is None:
        raise ValueError(f"cannot resolve revision {head!r}")
    fork = git.merge_base(base, head_commit)
    with detached_worktree(root, head_commit) as tree:
        on_head = _classify(run_case(tree, test_id, runner, timeout), test_id)
    with base_worktree(root, base, head_commit) as tree:
        _overlay(root, tree, base, head_commit)
        on_base = _classify(run_case(tree, test_id, runner, timeout), test_id)
    return RegressionReplay(test_id, fork, head_commit, on_base, on_head, _reason(on_base, on_head))


def _reason(base: RunResult, on_head: RunResult) -> Reason | None:
    for result in (on_head, base):
        if result.outcome in _RUN_REASONS:
            return _RUN_REASONS[result.outcome]
    if on_head.outcome == "failed":
        return "fails-on-head"
    if base.outcome == "passed":
        return "passes-on-base"
    return None


def _overlay(root: Path, tree: Path, base: str, head: str) -> None:
    git = Git(root)
    roots = test_roots(root, head)
    for item in changed_files(root, base, head):
        name = PurePosixPath(item.path).name
        if not (is_test_file(item.path, roots) or name == "conftest.py"):
            continue
        target = tree / item.path
        if item.status == "D":
            target.unlink(missing_ok=True)
            continue
        data = git.show_bytes(head, item.path)
        if data is None:
            raise ValueError(f"{item.path} is missing at {head}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def _classify(run: CaseRun, test_id: str) -> RunResult:
    output = run.log.strip()[-OUTPUT_ROOM:]
    if run.timed_out:
        return RunResult("timeout", output)
    broken = [case for case in run.cases if case.status in ("failure", "error")]
    if broken or not run.cases:
        pool = "\n".join([*(case.text for case in broken), run.log])
        if _IMPORT_ERROR.search(pool):
            return RunResult("import-error", output)
    if any(case.status == "error" for case in run.cases):
        return RunResult("setup-error", output)
    if not run.cases:
        if run.exit_code == 5 or (
            run.exit_code == 4
            and ("ERROR: not found:" in run.log or "ERROR: file or directory not found:" in run.log)
        ):
            return RunResult("not-collected", output)
        return RunResult("setup-error", output)
    if len(run.cases) > 1:
        return RunResult("ambiguous", output)
    case = next(iter(run.cases))
    if case.node_id != test_id:
        return RunResult("not-collected", output)
    status = case.status
    if status == "skipped":
        return RunResult("skipped", output)
    if status == "failure" and run.exit_code == 1:
        return RunResult("failed", output)
    if status == "passed" and run.exit_code == 0:
        return RunResult("passed", output)
    return RunResult("setup-error", output)
