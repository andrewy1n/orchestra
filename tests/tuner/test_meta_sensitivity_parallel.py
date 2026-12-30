"""Parallel meta-sensitivity cases. Importing the worker pool fails on the base tree."""

from __future__ import annotations

import itertools
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from textwrap import dedent

import pytest

from orchestra.canon.types import JsonValue
from orchestra.tuner.meta import sensitivity
from orchestra.tuner.meta.diff import added_lines
from orchestra.tuner.meta.sensitivity import (
    MAX_HUNKS,
    MAX_MUTANTS,
    MUTANT_BUDGET_SECONDS,
    SensitivityPlugin,
)
from orchestra.tuner.meta.worktree import WorkerPool
from orchestra.tuner.plugins.runner import FileRun
from orchestra.tuner.plugins.technique import TechniqueResult, validate_technique_result
from tests.tuner.test_meta_sensitivity import (
    RUNNER,
    _config,
    _context,
    _dict,
    _list,
    _make_repo,
    _worktree_count,
)

assert WorkerPool.__name__ == "WorkerPool"


def _run(
    root: Path,
    domain: str = "general",
    workers: int | None = None,
) -> TechniqueResult:
    selected = SensitivityPlugin()
    config = _config(RUNNER)
    if workers is not None:
        config = replace(config, verify_config={"meta-sensitivity": {"workers": workers}})
    result = selected.run(config, _context(root, domain))
    return validate_technique_result(selected, result)


_PARALLEL_BASE = dedent(
    """\
    def keep(a, b):
        return a > b


    def limit(n):
        return n < 1


    def extra():
        return 0
    """
)
_PARALLEL_HEAD = dedent(
    """\
    def keep(a, b):
        return a > b


    def limit(n):
        return n <= 1


    def extra():
        return 1
    """
)


def _module_tests(module: str) -> str:
    return dedent(
        f"""\
        from {module} import limit


        def test_limit():
            assert limit(1) is True
            assert limit(2) is False
        """
    )


def _parallel_repo(tmp_path: Path) -> Path:
    return _make_repo(
        tmp_path,
        {"a.py": _PARALLEL_BASE, "b.py": _PARALLEL_BASE},
        {
            "a.py": _PARALLEL_HEAD,
            "b.py": _PARALLEL_HEAD,
            "tests/test_a.py": _module_tests("a"),
            "tests/test_b.py": _module_tests("b"),
        },
    )


def _diff_lines(before: str, after: str) -> set[int]:
    left = before.splitlines()
    right = after.splitlines()
    found = {
        number
        for number, (one, two) in enumerate(zip(left, right, strict=False), start=1)
        if one != two
    }
    if len(left) != len(right):
        found.update(range(min(len(left), len(right)) + 1, max(len(left), len(right)) + 1))
    return found


def _overlaps(intervals: Sequence[tuple[float, float]]) -> bool:
    ordered = sorted(intervals)
    return any(right > start for (_, right), (start, _) in itertools.pairwise(ordered))


def test_workers_one_keeps_the_budget_limits() -> None:
    config = replace(_config(RUNNER), verify_config={"meta-sensitivity": {"workers": 1}})
    definition = SensitivityPlugin().execution_definition(config)
    assert definition["workers"] == 1
    assert definition["max_hunks"] == MAX_HUNKS
    assert definition["max_mutants"] == MAX_MUTANTS
    assert definition["budget_seconds"] == MUTANT_BUDGET_SECONDS
    assert definition["total_budget_seconds"] == sensitivity.TOTAL_BUDGET_SECONDS
    assert definition["baseline_timeout_seconds"] == sensitivity.BASELINE_TIMEOUT_SECONDS
    assert definition["test_timeout_seconds"] == sensitivity.TEST_TIMEOUT_SECONDS


@pytest.mark.parametrize("workers", [0, 5, True, "4"])
def test_workers_must_be_an_integer_from_one_to_four(workers: JsonValue) -> None:
    from orchestra.config.project_config import CheckSpec

    config = replace(
        _config(RUNNER),
        verify_config={"meta-sensitivity": {"workers": workers}},
        checks={
            "meta-sensitivity": CheckSpec(
                id="meta-sensitivity",
                kind="dynamic",
                plugin="meta-sensitivity",
                disposition="advise",
            )
        },
    )
    plugin = SensitivityPlugin()
    with pytest.raises(ValueError, match=r"\[verify\.meta-sensitivity\]\.workers"):
        plugin.validate_config(config)
    with pytest.raises(ValueError, match=r"\[verify\.meta-sensitivity\]\.workers"):
        plugin.execution_definition(config)


def test_parallel_and_serial_runs_give_the_same_verdict_and_sorted_output(tmp_path: Path) -> None:
    root = _parallel_repo(tmp_path)
    serial = _run(root, domain="guard-security", workers=1)
    parallel = _run(root, domain="guard-security", workers=sensitivity.MAX_WORKERS)
    assert serial.verdict == parallel.verdict == "fail"
    assert serial.output == parallel.output
    assert serial.output["not_noticed"]
    mutation = _dict(serial.output["mutation"])
    assert mutation["enabled"] is True
    run_count = mutation["run"]
    assert isinstance(run_count, int)
    assert run_count >= 1
    assert _worktree_count(root) == 1


def test_mutants_touch_only_changed_lines_and_each_worker_has_its_own_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _parallel_repo(tmp_path)
    changed = {
        name: {line.line for line in added_lines(root, "main", "HEAD", [name])}
        for name in ("a.py", "b.py")
    }
    keep_line = next(
        number for number, line in enumerate(_PARALLEL_HEAD.splitlines(), start=1) if ">" in line
    )
    assert keep_line not in changed["a.py"]
    assert keep_line not in changed["b.py"]
    head_text = {name: (root / name).read_text(encoding="utf-8") for name in changed}
    by_thread: dict[int, set[Path]] = {}
    homes: dict[int, set[Path]] = {}
    recorded = threading.Lock()
    gate = threading.Barrier(2)
    opened = threading.Event()
    real = sensitivity.run_file_cases

    def spy(
        tree: Path | str,
        test_file: str,
        runner: Sequence[str],
        timeout: float | None = None,
        *,
        env: Mapping[str, str] | None = None,
    ) -> FileRun:
        ident = threading.get_ident()
        workspace = Path(tree).resolve()
        assert env is not None
        home = Path(env["HOME"]).resolve()
        assert home.is_dir()
        assert home != workspace
        assert home != Path.home()
        with recorded:
            by_thread.setdefault(ident, set()).add(workspace)
            homes.setdefault(ident, set()).add(home)
        for name, original in head_text.items():
            current = (workspace / name).read_text(encoding="utf-8")
            if current != original:
                assert _diff_lines(original, current) <= changed[name]
        if not opened.is_set():
            try:
                gate.wait(timeout=10)
            except threading.BrokenBarrierError as exc:
                raise AssertionError("sensitivity cases did not run on two workers") from exc
            opened.set()
        return real(tree, test_file, runner, timeout, env=env)

    monkeypatch.setattr(sensitivity, "run_file_cases", spy)
    result = _run(root, domain="guard-security", workers=2)
    mutant_lines: list[tuple[str, int]] = []
    for name, entry in _dict(result.output["by_file"]).items():
        for mutant in _list(_dict(entry)["mutants"]):
            item = _dict(mutant)
            location = item["location"]
            assert isinstance(location, str)
            path, line_text = location.split(":")
            assert path == name
            line = int(line_text)
            assert line in changed[path]
            assert line != keep_line
            mutant_lines.append((path, line))
    assert mutant_lines
    assert all(len(paths) == 1 for paths in by_thread.values())
    assert all(len(paths) == 1 for paths in homes.values())
    trees = {next(iter(paths)) for paths in by_thread.values()}
    home_paths = {next(iter(paths)) for paths in homes.values()}
    assert len(trees) >= 2
    assert len(home_paths) >= 2
    assert trees.isdisjoint(home_paths)
    assert all(tree != root.resolve() for tree in trees)
    assert _worktree_count(root) == 1


def test_parallel_cases_overlap_while_one_worker_runs_them_in_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base: dict[str, str] = {}
    head: dict[str, str] = {}
    for index in range(4):
        base[f"m{index}.py"] = "def value():\n    return 0\n"
        head[f"m{index}.py"] = "def value():\n    return 1\n"
        head[f"tests/test_m{index}.py"] = (
            f"from m{index} import value\n\n\ndef test_value():\n    assert value() == 1\n"
        )
    root = _make_repo(tmp_path, base, head)
    delay = 0.2

    def time_cases(workers: int) -> list[tuple[int, Path, float, float]]:
        records: list[tuple[int, Path, float, float]] = []
        guard = threading.Lock()

        def slow(
            tree: Path | str,
            test_file: str,
            runner: Sequence[str],
            timeout: float | None = None,
            *,
            env: Mapping[str, str] | None = None,
        ) -> FileRun:
            del test_file, runner, timeout, env
            start = time.monotonic()
            time.sleep(delay)
            end = time.monotonic()
            with guard:
                records.append((threading.get_ident(), Path(tree).resolve(), start, end))
            return FileRun(outcomes={"case": "passed"}, report_written=True, timed_out=False)

        monkeypatch.setattr(sensitivity, "run_file_cases", slow)
        _run(root, workers=workers)
        return records

    parallel = time_cases(sensitivity.MAX_WORKERS)
    serial = time_cases(1)
    parallel_intervals = [(start, end) for _, _, start, end in parallel]
    serial_intervals = [(start, end) for _, _, start, end in serial]
    assert len(parallel) >= 4
    assert _overlaps(parallel_intervals)
    assert not _overlaps(serial_intervals)
    span = max(end for _, end in parallel_intervals) - min(start for start, _ in parallel_intervals)
    duration = sum(end - start for start, end in parallel_intervals)
    assert span < duration
    by_thread: dict[int, set[Path]] = {}
    for ident, path, _, _ in parallel:
        by_thread.setdefault(ident, set()).add(path)
    owners: dict[Path, int] = {}
    for ident, paths in by_thread.items():
        assert len(paths) == 1
        path = next(iter(paths))
        assert owners.get(path, ident) == ident
        owners[path] = ident
    assert len(owners) >= 2
    assert len({path for _, path, _, _ in serial}) == 1
    assert _worktree_count(root) == 1


def test_selection_is_computed_once_per_path_and_selections_returns_a_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[list[str]] = []

    def fake_select(
        root: Path, changes: object, paths: list[str], *args: object, **kwargs: object
    ) -> sensitivity.TargetSelection:
        calls.append(paths)
        return sensitivity.TargetSelection(files=(f"tests/test_{paths[0]}.py",), dropped=0)

    monkeypatch.setattr(sensitivity, "select_test_targets", fake_select)
    worker = sensitivity.Worker(tree=tmp_path, home=tmp_path)
    session = sensitivity._Session(
        WorkerPool((worker,)), tmp_path, [], ["tests"], RUNNER, 1.0, 100.0, lambda: 0.0
    )

    first = session.selection("a")
    assert session.selection("a") is first
    assert session.targets("b") == ("tests/test_b.py",)

    assert calls == [["a"], ["b"]]
    listed = session.selections()
    assert set(listed) == {"a", "b"}
    listed.clear()
    assert set(session.selections()) == {"a", "b"}
