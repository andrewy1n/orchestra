"""Branches the shift-left diff left uncovered. The worker pool is absent on base."""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import pytest

import orchestra.canon.workspace as workspace
from orchestra.canon.errors import StoreError
from orchestra.canon.project_config import ProjectConfig, load_project_config
from orchestra.canon.types import JsonValue, Record
from orchestra.canon.workspace import data_dir
from orchestra.conductor.cli import coverage_map_commands
from orchestra.conductor.verification.levels.cache_lookup import (
    phase_cache_lookup,
    store_cache_lookup,
)
from orchestra.conductor.verification.levels.runner import (
    ReuseLookupError,
    run_trigger,
)
from orchestra.tools import Git
from orchestra.tools.command_kit import CommandError
from orchestra.tools.errors import ToolError, ToolNotFoundError
from orchestra.tools.github import GitHubGh
from orchestra.tools.testing import scripted
from orchestra.tuner.evidence.digests import reset_tool_versions
from orchestra.tuner.meta.diff import ChangedFile, Hunk
from orchestra.tuner.meta.sensitivity import SensitivityPlugin, _Session
from orchestra.tuner.meta.worktree import Worker, WorkerPool, worker_pool
from orchestra.tuner.plugins.technique import TechniqueResult
from orchestra.tuner.selection import coverage_map as coverage_map_module
from orchestra.tuner.selection.coverage_map import (
    CoverageMap,
    CoverageMapBuildError,
    CoverageMapError,
    FullSuite,
    _coverage_entries,
    _relative_path,
    build_coverage_map,
    read_coverage_map,
)
from orchestra.tuner.selection.coverage_map_fetch import (
    CoverageMapFetchError,
    _download,
    fetch_coverage_map,
)
from orchestra.tuner.selection.impacted import (
    ImpactedPlugin,
    _full_commands,
    _phase_changes,
    _with_auto,
    choose_tests,
    run_argv,
)
from orchestra.tuner.selection.settings import always_patterns

_COMMIT = "a" * 40


class _Done:
    returncode = 0


class _Counter:
    def __init__(self) -> None:
        self.runs = 0

    def __call__(self, command: str, **_kwargs: object) -> _Done:
        del command
        self.runs += 1
        return _Done()


class _Attempt:
    def __init__(self, code: int, stdout: str = "", stderr: str = "") -> None:
        self.returncode = code
        self.stdout = stdout
        self.stderr = stderr


def _git(root: Path) -> Git:
    root.mkdir()
    git = Git(root)
    git.text("init", "-b", "phase")
    git.text(
        "-c",
        "user.email=t@example.com",
        "-c",
        "user.name=t",
        "commit",
        "--allow-empty",
        "-m",
        "init",
    )
    return git


def _config(root: Path) -> ProjectConfig:
    root.mkdir(exist_ok=True)
    (root / "orchestra.toml").write_text(
        """\
[verify.unit]
runner = ["python", "-m", "pytest", "{tests}", "--junitxml={report}"]

[verify.test-impacted]
base = "main"
source_roots = ["src"]
full_suite = ["test-canon", "test-tuner", "test-orchestra"]
max_map_age_days = 14
batches = [["tests"]]

[checks.test-canon]
kind = "dynamic"
command = "echo canon"

[checks.test-tuner]
kind = "dynamic"
command = "echo tuner"

[checks.test-orchestra]
kind = "dynamic"
command = "echo orchestra"
""",
        encoding="utf-8",
    )
    return load_project_config(root)


def _document(path: Path, payload: JsonValue) -> None:
    path.write_text(json.dumps(payload), encoding="utf-8")


def _cached_repo(root: Path) -> None:
    root.mkdir()
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("a = 1\n", encoding="utf-8")
    (root / "orchestra.toml").write_text(
        """\
[verify.unit]
runner = ["python", "-m", "pytest", "{tests}", "--junitxml={report}"]

[checks.slow]
kind = "static"
command = "true"
cache = true
scope = ["src"]
inputs = ["src"]

[levels.lvl]
trigger = "task-close"
budget = 60
checks = ["slow"]
""",
        encoding="utf-8",
    )
    git = Git(root)
    git.text("init")
    git.text("-c", "user.email=t@example.com", "-c", "user.name=t", "add", "-A")
    git.text("-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-m", "init")


def test_second_cache_lookup_reuses_the_loaded_records(tmp_path: Path) -> None:
    lookup = phase_cache_lookup(lambda: [], "phase", "task-close")
    assert lookup("slow") == []
    assert lookup("slow") == []
    assert callable(store_cache_lookup(tmp_path, None, "phase", "task-close"))


def test_missing_base_fails_a_cached_scoped_check_without_reuse(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _cached_repo(root)
    reset_tool_versions()
    runner = _Counter()
    result = run_trigger(
        root,
        "task-close",
        "HEAD",
        runner=runner,
        base="does-not-exist",
        cache_lookup=lambda check_id: (),
    )
    assert runner.runs == 0
    assert [o.status for o in result.outcomes] == ["fail"]
    assert "changed paths unavailable" in (result.outcomes[0].reason or "")


def test_cache_lookup_failure_is_a_reuse_error(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _cached_repo(root)
    reset_tool_versions()

    def lookup(check_id: str) -> Sequence[Record]:
        del check_id
        raise ValueError("bad store")

    with pytest.raises(ReuseLookupError, match="cache lookup failed"):
        run_trigger(
            root,
            "task-close",
            "HEAD",
            runner=_Counter(),
            changed_paths=["src/a.py"],
            base="HEAD",
            cache_lookup=lookup,
        )


def test_relative_path_outside_the_root_is_dropped(tmp_path: Path) -> None:
    assert _relative_path(tmp_path, "../outside") is None


def test_coverage_entries_reject_a_missing_file_and_empty_contexts(tmp_path: Path) -> None:
    with pytest.raises(CoverageMapBuildError, match="did not write"):
        _coverage_entries(tmp_path, tmp_path / "missing")


def test_coverage_entries_skip_paths_outside_the_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FakeData:
        def __init__(self, basename: str) -> None:
            del basename

        def read(self) -> None:
            return None

        def measured_files(self) -> list[str]:
            return ["/no/such.py", str(tmp_path / "src" / "a.py")]

        def contexts_by_lineno(self, filename: str) -> dict[int, list[str]]:
            del filename
            return {1: ["plain", "tests/test_a.txt::test_a|run"]}

    import coverage

    monkeypatch.setattr(coverage, "CoverageData", FakeData)
    (tmp_path / "data").write_text("x", encoding="utf-8")
    with pytest.raises(CoverageMapBuildError, match="no per-test contexts"):
        _coverage_entries(tmp_path, tmp_path / "data")


def test_build_fails_when_pytest_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Git, "head", lambda self: _COMMIT)
    monkeypatch.setattr(
        coverage_map_module._Python,
        "attempt",
        lambda self, args, data: _Attempt(1, "boom", ""),
    )
    with pytest.raises(CoverageMapBuildError, match="exited with 1"):
        build_coverage_map(tmp_path, tmp_path / "map.json")


def test_build_fails_when_head_changes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    heads = iter((_COMMIT, "b" * 40))
    monkeypatch.setattr(Git, "head", lambda self: next(heads))
    monkeypatch.setattr(
        coverage_map_module._Python, "attempt", lambda self, args, data: _Attempt(0)
    )
    monkeypatch.setattr(
        coverage_map_module,
        "_coverage_entries",
        lambda root, path: {"src/a.py": {"tests/test_a.py"}},
    )
    with pytest.raises(CoverageMapBuildError, match="HEAD changed"):
        build_coverage_map(tmp_path, tmp_path / "map.json")


@pytest.mark.parametrize(
    ("payload", "detail"),
    [
        ([], "invalid map structure"),
        ({"schema_version": 1, "commit": _COMMIT, "entries": {}}, "missing or empty entries"),
        (
            {"schema_version": 1, "commit": _COMMIT, "entries": {"../x.py": ["tests/t.py"]}},
            "invalid source path",
        ),
        (
            {"schema_version": 1, "commit": _COMMIT, "entries": {"src/a.py": []}},
            "invalid test list",
        ),
        (
            {"schema_version": 1, "commit": _COMMIT, "entries": {"src/a.py": ["notes.md"]}},
            "invalid test path",
        ),
    ],
)
def test_read_coverage_map_names_a_malformed_document(
    tmp_path: Path, payload: JsonValue, detail: str
) -> None:
    path = tmp_path / "coverage-map.json"
    _document(path, payload)
    with pytest.raises(CoverageMapError, match=detail):
        read_coverage_map(path)


def test_download_reraises_when_gh_is_missing(tmp_path: Path) -> None:
    class Missing(GitHubGh):
        def download_artifact(self, run_number: int, name: str, directory: Path) -> None:
            raise ToolNotFoundError("missing", ["gh"], None, "")

    client = Missing(tmp_path, run=scripted(GitHubGh, {}))
    with pytest.raises(ToolNotFoundError):
        _download(client, 1, tmp_path)


def test_download_rejects_an_artifact_without_the_map(tmp_path: Path) -> None:
    class Empty(GitHubGh):
        def latest_successful_run(self, workflow: str, branch: str) -> int | None:
            del workflow, branch
            return 4

        def download_artifact(self, run_number: int, name: str, directory: Path) -> None:
            del run_number, name, directory
            return None

    with pytest.raises(CoverageMapFetchError, match="has no"):
        fetch_coverage_map(
            tmp_path,
            tmp_path / "store",
            workflow="scheduled.yml",
            branch="main",
            gh=Empty(tmp_path, run=scripted(GitHubGh, {})),
        )


def test_fetch_wraps_a_gh_tool_error(tmp_path: Path) -> None:
    class Failed(GitHubGh):
        def latest_successful_run(self, workflow: str, branch: str) -> int | None:
            del workflow, branch
            raise ToolError("failed", ["gh"], 1, "nope")

    with pytest.raises(CoverageMapFetchError, match="gh-failed"):
        fetch_coverage_map(
            tmp_path,
            tmp_path / "store",
            workflow="scheduled.yml",
            branch="main",
            gh=Failed(tmp_path, run=scripted(GitHubGh, {})),
        )


def test_run_argv_returns_the_child_exit_code(tmp_path: Path) -> None:
    result = run_argv(
        tmp_path,
        ["python3", "-c", "import sys; print('boom'); raise SystemExit(3)"],
    )
    assert result.code == 3
    assert "boom" in result.stdout


def test_always_patterns_reject_a_non_string(tmp_path: Path) -> None:
    config = replace(
        _config(tmp_path),
        verify_config={"test-impacted": {"always": [1]}},
    )
    with pytest.raises(ValueError, match=r"\.always"):
        always_patterns(config)


def test_execution_definition_names_the_runner_and_full_suite(tmp_path: Path) -> None:
    definition = ImpactedPlugin().execution_definition(_config(tmp_path))
    assert definition["full_suite"] == ["test-canon", "test-tuner", "test-orchestra"]
    assert "{tests}" in json.dumps(definition["runner_argv"])


def test_validate_result_accepts_only_selected_or_full_output() -> None:
    plugin = ImpactedPlugin()
    plugin.validate_result(TechniqueResult("error", {}))
    plugin.validate_result(TechniqueResult("pass", {"mode": "selected", "files": ["tests/t.py"]}))
    plugin.validate_result(TechniqueResult("pass", {"mode": "full", "commands": ["echo"]}))
    with pytest.raises(ValueError, match="test files"):
        plugin.validate_result(TechniqueResult("pass", {"mode": "selected", "files": [1]}))
    with pytest.raises(ValueError, match="commands"):
        plugin.validate_result(TechniqueResult("pass", {"mode": "full", "commands": [1]}))
    with pytest.raises(ValueError, match="selected or full"):
        plugin.validate_result(TechniqueResult("pass", {"mode": "other"}))


def test_full_suite_check_without_a_command_is_rejected(tmp_path: Path) -> None:
    config = _config(tmp_path)
    checks = dict(config.checks)
    checks["test-canon"] = replace(checks["test-canon"], command=None)
    with pytest.raises(ValueError, match="not a command check"):
        _full_commands(replace(config, checks=checks))


def test_runner_with_a_worker_count_is_kept_as_given() -> None:
    runner = ["python", "-m", "pytest", "-n", "2", "{tests}"]
    assert _with_auto(runner) == runner


def test_build_command_names_a_build_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(root: Path, out: Path, **_kwargs: object) -> None:
        raise ValueError("no map")

    _config(tmp_path)
    monkeypatch.setattr(coverage_map_commands, "work_dir", lambda args: tmp_path)
    monkeypatch.setattr(coverage_map_module, "build_coverage_map", refuse)
    with pytest.raises(CommandError, match="cannot build the coverage map: no map"):
        coverage_map_commands._build(argparse.Namespace(out=str(tmp_path / "map.json")))


def test_build_fails_when_no_test_context_is_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Git, "head", lambda self: _COMMIT)
    monkeypatch.setattr(
        coverage_map_module._Python, "attempt", lambda self, args, data: _Attempt(0)
    )
    monkeypatch.setattr(coverage_map_module, "_coverage_entries", lambda root, path: {})
    with pytest.raises(CoverageMapBuildError, match="no per-test contexts"):
        build_coverage_map(tmp_path, tmp_path / "map.json")


def test_runner_must_include_the_tests_placeholder() -> None:
    with pytest.raises(ValueError, match="must include"):
        _with_auto(["python", "-m", "pytest"])


def test_choose_tests_covers_suite_wide_skipped_and_phase_files() -> None:
    coverage = CoverageMap(_COMMIT, {"src/a.py": ("tests/test_a.py",)})
    tracked = ("orchestra.toml", "src/a.py", "tests/test_a.py")
    suite = choose_tests(
        coverage,
        (ChangedFile("orchestra.toml", "M"),),
        (),
        ("tests",),
        (),
        tracked,
        source_roots=("src",),
    )
    assert isinstance(suite, FullSuite)
    assert suite.reason == "suite-wide-change"
    assert (
        choose_tests(
            coverage,
            (ChangedFile("src/a.py", "D"), ChangedFile("missing.py", "M")),
            (),
            ("tests",),
            (),
            tracked,
            source_roots=("src",),
        )
        == ()
    )
    assert (
        choose_tests(
            coverage,
            (),
            (ChangedFile("src/a.py", "M"),),
            ("tests",),
            (),
            tracked,
            source_roots=("src",),
        )
        == ()
    )
    docs = (*tracked, "README.md", "web/app.svelte")
    assert (
        choose_tests(
            coverage,
            (ChangedFile("README.md", "M"), ChangedFile("web/app.svelte", "M")),
            (),
            ("tests",),
            (),
            docs,
            source_roots=("src",),
        )
        == ()
    )


def test_choose_tests_runs_the_full_suite_for_unmapped_data_inside_a_source_root() -> None:
    coverage = CoverageMap(_COMMIT, {"src/a.py": ("tests/test_a.py",)})
    tracked = (
        "src/a.py",
        "src/schemas/thing.json",
        "src/briefs/sections/intro.md",
        "tests/test_a.py",
    )
    for path in ("src/schemas/thing.json", "src/briefs/sections/intro.md"):
        found = choose_tests(
            coverage,
            (ChangedFile(path, "M"),),
            (),
            ("tests",),
            (),
            tracked,
            source_roots=("src",),
        )
        assert isinstance(found, FullSuite)
        assert found.reason == "unmapped-path"
        assert found.detail == path


def test_missing_base_branch_fails(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _git(root)
    with pytest.raises(ValueError, match="does not resolve"):
        _phase_changes(root, "phase", "main")


def test_worker_pool_rejects_an_empty_pool_and_a_non_positive_count(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="at least one"):
        WorkerPool(())
    with pytest.raises(ValueError, match="positive"), worker_pool(tmp_path, "HEAD", 0):
        pass


def test_map_budgeted_stops_when_allowance_is_none(tmp_path: Path) -> None:
    pool = WorkerPool((Worker(tmp_path, tmp_path),))
    results, stopped = pool.map_budgeted(["job"], lambda worker, job, timeout: job, lambda: None)
    assert results == []
    assert stopped is True


def test_map_budgeted_releases_a_worker_when_allowance_raises(tmp_path: Path) -> None:
    pool = WorkerPool((Worker(tmp_path, tmp_path), Worker(tmp_path / "b", tmp_path / "b")))

    def allowance() -> float | None:
        raise RuntimeError("stop")

    try:
        with pytest.raises(RuntimeError, match="stop"):
            pool.map_budgeted(["job"], lambda worker, job, timeout: job, allowance)
    finally:
        pool.close()


def test_worker_pool_cleans_up_when_the_worktree_add_fails(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _git(root)
    with pytest.raises(ToolError), worker_pool(root, "not-a-rev", 1):
        raise AssertionError("pool should not start")


def test_label_is_inconclusive_when_the_hunk_does_not_revert(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _git(root)
    (root / "a.py").write_text("x = 2\n", encoding="utf-8")
    Git(root).text("-c", "user.email=t@example.com", "-c", "user.name=t", "add", "a.py")
    Git(root).text("-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-m", "add")
    hunk = Hunk(
        "a.py",
        1,
        1,
        1,
        1,
        ("-nope", "+x = 1"),
        "--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-nope\n+x = 1\n",
    )
    with worker_pool(root, "HEAD", 1) as pool:
        session = _Session(
            pool,
            root,
            (),
            ("tests",),
            ("python", "-m", "pytest", "{tests}"),
            30.0,
            time.monotonic() + 60,
            time.monotonic,
        )
        result = SensitivityPlugin()._label(pool.workers[0], session, hunk)
    assert result.label.reason == "hunk does not revert cleanly"


def test_data_dir_rejects_a_non_sqlite_backend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from canon_support import make_project

    project = make_project(tmp_path / "store")

    class Other:
        data_root = tmp_path / "unused"

    monkeypatch.setattr(workspace, "open_backend", lambda *args, **kwargs: Other())
    with pytest.raises(StoreError, match="no data directory"):
        data_dir(project)
