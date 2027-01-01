"""The test-impacted plugin selects tests from a fixture map and a fake runner."""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from unittest.mock import patch

import pytest

from orchestra.canon.extensions import resolve_plugin
from orchestra.config.project_config import ProjectConfig, load_project_config
from orchestra.tools import Git, pinned_code
from orchestra.tuner.plugins.api import EarlierResult, PluginContext
from orchestra.tuner.plugins.technique import TechniqueResult
from orchestra.tuner.selection.coverage_map import CoverageMapError, can_load_tests
from orchestra.tuner.selection.impacted import PLUGIN_ID, ImpactedPlugin, RunResult, run_argv
from orchestra.tuner.selection.settings import source_roots

_CONFIG = """\
[verify.unit]
runner = ["python", "-m", "pytest", "{tests}", "--junitxml={report}"]

[verify.test-impacted]
base = "main"
source_roots = ["pkg", "tests"]
full_suite = ["test-canon", "test-tuner", "test-orchestra"]
max_map_age_days = 14
batches = [["tests"]]
always = ["tests/test_*_guard.py"]
suite_wide = ["tests/config/**"]

[checks.test-canon]
kind = "dynamic"
command = "echo canon"

[checks.test-tuner]
kind = "dynamic"
command = "echo tuner"

[checks.test-orchestra]
kind = "dynamic"
command = "echo orchestra"
"""

_MAPPED = (
    "tests/test_app.py",
    "tests/test_phase.py",
    "tests/test_store_guard.py",
)


_BUILT_AT = 1_577_836_800
_DAY = 86400


def _dated(epoch: int) -> dict[str, str]:
    stamp = f"{epoch} +0000"
    return {"GIT_COMMITTER_DATE": stamp, "GIT_AUTHOR_DATE": stamp}


@dataclass(frozen=True)
class Repo:
    root: Path
    config: ProjectConfig
    map_path: Path
    main: str


def _git(root: Path, *args: str) -> str:
    return Git(root).text(*args)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _repo(tmp_path: Path, *, nested_fixture: bool = False) -> Repo:
    root = tmp_path / "project"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "test")
    if nested_fixture:
        _write(root / "pytest.ini", "[pytest]\nnorecursedirs = .* fixtures\n")
        _write(root / "tests/fixtures/subject/tests/test_widget.py", "raise RuntimeError\n")
    _write(root / "orchestra.toml", _CONFIG)
    _write(root / "app.py", "x = 1\n")
    _write(root / "notes.md", "notes\n")
    _write(root / "README.md", "readme\n")
    _write(root / "tests" / "test_app.py", "def test_app():\n    assert True\n")
    _write(root / "tests" / "test_notes.py", "def test_notes():\n    assert True\n")
    _write(root / "tests" / "test_store_guard.py", "def test_guard():\n    assert True\n")
    _git(root, "add", "-A")
    with patch.dict(os.environ, _dated(_BUILT_AT)):
        _git(root, "commit", "-qm", "base")
    main = _git(root, "rev-parse", "HEAD")
    _git(root, "branch", "phase/ph")
    _git(root, "switch", "-q", "phase/ph")
    _write(root / "tests" / "test_phase.py", "def test_phase():\n    assert True\n")
    _git(root, "add", "tests/test_phase.py")
    _git(root, "commit", "-qm", "phase test")
    map_path = tmp_path / "coverage-map.json"
    map_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "commit": main,
                "entries": {
                    "app.py": ["tests/test_app.py"],
                    "notes.md": ["tests/test_notes.py"],
                },
            }
        ),
        encoding="utf-8",
    )
    return Repo(root, load_project_config(root), map_path, main)


def _commit(root: Path, branch: str, write: Callable[[Path], None]) -> str:
    _git(root, "checkout", "-q", "-B", branch, "phase/ph")
    write(root)
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", branch)
    return _git(root, "rev-parse", "HEAD")


def _touch(root: Path, path: str) -> None:
    target = root / path
    if target.is_file():
        target.write_text(target.read_text(encoding="utf-8") + "\n# touched\n", encoding="utf-8")
        return
    _write(target, "# touched\n")


def _run(
    repo: Repo,
    base: str,
    head: str,
    *,
    map_path: Path | None = None,
    code: int = 0,
    earlier: EarlierResult | None = None,
) -> tuple[TechniqueResult, list[list[str]]]:
    calls: list[list[str]] = []

    def fake(_root: Path, argv: Sequence[str]) -> RunResult:
        calls.append(list(argv))
        if code == 0:
            return RunResult(0)
        return RunResult(code, f"FAILED tests/test_app.py::test_app\nexit {code}\n", "stderr tail")

    plugin = ImpactedPlugin(run=fake, map_path=repo.map_path if map_path is None else map_path)
    result = plugin.run(
        repo.config,
        PluginContext(
            root=repo.root,
            stage="task",
            revision=head,
            kind="deliver",
            domain="general",
            base_revision=base,
            phase_head=head,
            earlier_result=earlier,
        ),
    )
    return result, calls


def _reduced(result: TechniqueResult) -> list[tuple[str, str, int]]:
    cases = result.output["reduced"]
    assert isinstance(cases, list)
    found: list[tuple[str, str, int]] = []
    for case in cases:
        assert isinstance(case, dict)
        path, reason, count = case["path"], case["reason"], case["tests"]
        assert isinstance(path, str) and isinstance(reason, str) and isinstance(count, int)
        found.append((path, reason, count))
    return found


def _pytest_files(calls: list[list[str]]) -> tuple[str, ...]:
    assert len(calls) == 1
    argv = calls[0]
    assert argv[argv.index("-n") + 1] == "auto"
    return tuple(arg for arg in argv if arg.endswith(".py"))


def test_plugin_is_registered() -> None:
    factory = resolve_plugin("tuner.verify", PLUGIN_ID).load()
    assert factory is ImpactedPlugin


def test_mapped_source_selects_covering_tests_phase_tests_and_always_globs(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    head = _commit(repo.root, "change-app", lambda root: _write(root / "app.py", "x = 2\n"))

    result, calls = _run(repo, "phase/ph", head)

    assert result.verdict == "pass"
    assert result.output["files"] == list(_MAPPED)
    assert result.output["reduced"] == []
    assert "reduced" not in str(result.output["summary"])
    assert _pytest_files(calls) == _MAPPED
    assert calls[0][:5] == ["python", "-m", "pytest", "-n", "auto"]


def test_a_retired_coverage_target_is_skipped(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _git(repo.root, "mv", "tests/test_app.py", "tests/test_relocated_app.py")
    _git(repo.root, "commit", "-qm", "relocate test")
    _git(repo.root, "switch", "-qc", "relocated-phase")
    _git(repo.root, "branch", "-f", "phase/ph", "HEAD")
    head = _commit(repo.root, "change-app", lambda root: _write(root / "app.py", "x = 2\n"))

    result, calls = _run(repo, "phase/ph", head)

    assert "tests/test_app.py" not in _pytest_files(calls)
    assert "tests/test_relocated_app.py" in _pytest_files(calls)
    assert _reduced(result) == [("app.py", "retired-test-path", 1)]
    assert "reduced selection" in str(result.output["summary"])


def test_changed_test_file_always_runs(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    head = _commit(
        repo.root,
        "change-test",
        lambda root: _write(root / "tests" / "test_new.py", "def test_new():\n    assert True\n"),
    )

    result, calls = _run(repo, "phase/ph", head)

    selected = (
        "tests/test_new.py",
        "tests/test_phase.py",
        "tests/test_store_guard.py",
    )
    assert result.verdict == "pass"
    assert result.output["files"] == list(selected)
    assert _pytest_files(calls) == selected


def test_a_changed_test_with_a_non_ascii_name_runs(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    head = _commit(repo.root, "change-test", lambda root: _touch(root, "tests/test_café.py"))

    _result, calls = _run(repo, "phase/ph", head)

    assert "tests/test_café.py" in _pytest_files(calls)


def test_a_new_source_file_selects_its_test_with_a_non_ascii_name(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _git(repo.root, "checkout", "-q", "phase/ph")
    _write(repo.root / "tests/test_café.py", "import pkg.fresh\n")
    _git(repo.root, "add", "-A")
    _git(repo.root, "commit", "-qm", "test")
    head = _commit(repo.root, "add-source", lambda root: _touch(root, "pkg/fresh.py"))

    _result, calls = _run(repo, "phase/ph", head)

    assert "tests/test_café.py" in _pytest_files(calls)


def _delete(*paths: str) -> Callable[[Path], None]:
    def remove(root: Path) -> None:
        for path in paths:
            (root / path).unlink()

    return remove


def _add_to_phase(repo: Repo, path: str, text: str) -> None:
    _git(repo.root, "checkout", "-q", "phase/ph")
    _write(repo.root / path, text)
    _git(repo.root, "add", "-A")
    _git(repo.root, "commit", "-qm", path)


def test_a_deleted_source_file_selects_the_tests_that_cover_it(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    head = _commit(repo.root, "delete-app", _delete("app.py"))

    _result, calls = _run(repo, "phase/ph", head)

    assert _pytest_files(calls) == _MAPPED


def test_a_source_file_deleted_with_its_test_runs_neither(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    head = _commit(repo.root, "delete-both", _delete("app.py", "tests/test_app.py"))

    _result, calls = _run(repo, "phase/ph", head)

    assert _pytest_files(calls) == ("tests/test_phase.py", "tests/test_store_guard.py")


def test_a_deleted_conftest_selects_the_tests_below_its_directory(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _add_to_phase(repo, "tests/unit/conftest.py", "x = 1\n")
    _add_to_phase(repo, "tests/unit/test_unit.py", "def test_unit():\n    pass\n")
    head = _commit(repo.root, "delete-conftest", _delete("tests/unit/conftest.py"))

    result, calls = _run(repo, "phase/ph", head)

    assert "tests/unit/test_unit.py" in _pytest_files(calls)
    assert _reduced(result) == [("tests/unit/conftest.py", "conftest-change", 1)]


def test_a_deleted_unmapped_source_file_selects_a_test_that_names_it(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _add_to_phase(repo, "pkg/fresh.py", "x = 1\n")
    _add_to_phase(repo, "tests/test_fresh.py", "import pkg.fresh\n")
    head = _commit(repo.root, "delete-fresh", _delete("pkg/fresh.py"))

    _result, calls = _run(repo, "phase/ph", head)

    assert "tests/test_fresh.py" in _pytest_files(calls)


def test_a_deleted_file_that_no_test_names_is_not_covered(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _add_to_phase(repo, "pkg/fresh.py", "x = 1\n")
    head = _commit(repo.root, "delete-fresh", _delete("pkg/fresh.py"))

    result, _calls = _run(repo, "phase/ph", head)

    assert result.verdict == "pass"
    assert _reduced(result) == [("pkg/fresh.py", "unmapped-path", 0)]
    assert "not covered: pkg/fresh.py" in str(result.output["summary"])
    assert "full suite in phase verification" in str(result.output["summary"])


def _reader_of_fresh(repo: Repo) -> None:
    _add_to_phase(repo, "pkg/fresh.py", "x = 1\n")
    _add_to_phase(repo, "app.py", "import pkg.fresh\n")


def test_a_retired_test_behind_a_reader_is_skipped(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _reader_of_fresh(repo)
    _git(repo.root, "rm", "-q", "tests/test_app.py")
    _git(repo.root, "commit", "-qm", "retire test")
    head = _commit(repo.root, "update-fresh", lambda root: _write(root / "pkg/fresh.py", "x = 2\n"))

    result, calls = _run(repo, "phase/ph", head)

    assert "tests/test_app.py" not in _pytest_files(calls)
    assert _reduced(result) == [("pkg/fresh.py", "unmapped-path", 0)]


def test_a_deleted_mapped_file_outside_the_source_roots_selects_its_tests(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    head = _commit(repo.root, "delete-notes", _delete("notes.md"))

    _result, calls = _run(repo, "phase/ph", head)

    assert "tests/test_notes.py" in _pytest_files(calls)


def test_mapped_non_python_file_selects_its_tests(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    head = _commit(repo.root, "change-notes", lambda root: _write(root / "notes.md", "changed\n"))

    result, calls = _run(repo, "phase/ph", head)

    selected = (
        "tests/test_notes.py",
        "tests/test_phase.py",
        "tests/test_store_guard.py",
    )
    assert result.output["files"] == list(selected)
    assert _pytest_files(calls) == selected


@pytest.mark.parametrize(
    "path", ["orchestra.toml", "pyproject.toml", "uv.lock", "conftest.py", "tests/conftest.py"]
)
def test_a_suite_wide_change_selects_the_suite_wide_patterns(tmp_path: Path, path: str) -> None:
    repo = _repo(tmp_path)
    _add_to_phase(repo, "tests/config/test_settings.py", "def test_settings():\n    pass\n")
    _git(repo.root, "branch", "settled")
    branch = "change-" + path.replace("/", "-").replace(".", "-")
    head = _commit(repo.root, branch, lambda root: _touch(root, path))

    result, calls = _run(repo, "settled", head)

    assert "tests/config/test_settings.py" in _pytest_files(calls)
    assert "tests/test_notes.py" not in _pytest_files(calls)
    assert _reduced(result) == [(path, "suite-wide-change", 1)]
    assert "reduced selection" in str(result.output["summary"])


@pytest.mark.parametrize("path", ["nested/conftest.py", "café/conftest.py"])
def test_another_conftest_without_tests_below_it_is_not_covered(tmp_path: Path, path: str) -> None:
    repo = _repo(tmp_path)
    head = _commit(repo.root, "change-conftest", lambda root: _touch(root, path))

    result, _calls = _run(repo, "phase/ph", head)

    assert result.verdict == "pass"
    assert _reduced(result) == [(path, "conftest-change", 0)]


@pytest.mark.parametrize("path", ["unseen.py", "pkgextra.py"])
def test_a_file_outside_each_source_root_has_no_parent_step(tmp_path: Path, path: str) -> None:
    repo = _repo(tmp_path)
    head = _commit(repo.root, "add-outside", lambda root: _write(root / path, "x = 1\n"))

    result, calls = _run(repo, "phase/ph", head)

    assert "tests/test_app.py" not in _pytest_files(calls)
    assert _reduced(result) == [(path, "unmapped-path", 0)]


def _map_sources(repo: Repo, entries: dict[str, list[str]]) -> None:
    repo.map_path.write_text(
        json.dumps({"schema_version": 1, "commit": repo.main, "entries": entries}),
        encoding="utf-8",
    )


def test_a_new_package_selects_the_tests_of_the_nearest_parent_with_mapped_files(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    _map_sources(
        repo,
        {
            "pkg/__init__.py": ["tests/test_notes.py"],
            "pkg/core.py": ["tests/test_app.py"],
            "pkg/other/deep.py": ["tests/test_notes.py"],
        },
    )

    def write(root: Path) -> None:
        _write(root / "pkg/newpkg/__init__.py", "")
        _write(root / "pkg/newpkg/leaf.py", "x = 1\n")

    head = _commit(repo.root, "add-package", write)

    result, calls = _run(repo, "phase/ph", head)

    assert "tests/test_app.py" in _pytest_files(calls)
    assert "tests/test_notes.py" not in _pytest_files(calls)
    assert ("pkg/newpkg/leaf.py", "unmapped-path", 1) in _reduced(result)


def test_the_parent_step_stops_at_the_source_root(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    head = _commit(repo.root, "add-leaf", lambda root: _write(root / "pkg/leaf.py", "x = 1\n"))

    result, _calls = _run(repo, "phase/ph", head)

    assert _reduced(result) == [("pkg/leaf.py", "unmapped-path", 0)]


def test_a_name_is_followed_through_the_files_that_the_change_adds(tmp_path: Path) -> None:
    repo = _repo(tmp_path)

    def write(root: Path) -> None:
        _write(root / "pkg/inner.py", "x = 1\n")
        _write(root / "pkg/outer.py", "import pkg.inner\n")
        _write(root / "app.py", "import pkg.outer\n")

    head = _commit(repo.root, "add-chain", write)

    result, calls = _run(repo, "phase/ph", head)

    assert "tests/test_app.py" in _pytest_files(calls)
    assert ("pkg/inner.py", "unmapped-path", 1) in _reduced(result)


def test_data_in_no_batch_selects_the_tests_that_name_it(tmp_path: Path) -> None:
    repo = _without_tests_as_source(_repo(tmp_path))
    table = {**repo.config.verify_config[PLUGIN_ID], "batches": [["tests/unit"]]}
    repo = replace(repo, config=replace(repo.config, verify_config={PLUGIN_ID: table}))
    _add_to_phase(repo, "tests/unit/test_pins.py", 'PINS = "layout_pins.txt"\n')
    _git(repo.root, "branch", "settled")
    head = _commit(
        repo.root, "change-pins", lambda root: _touch(root, "tests/layout/layout_pins.txt")
    )

    result, _calls = _run(repo, "settled", head)

    assert _reduced(result) == [("tests/layout/layout_pins.txt", "unmapped-fixture", 1)]
    files = result.output["files"]
    assert isinstance(files, list) and "tests/unit/test_pins.py" in files


@pytest.mark.parametrize("path", ["README.md", "AGENTS.md", "conf/settings.toml", "web/app.svelte"])
def test_unmapped_non_python_file_selects_no_extra_tests(tmp_path: Path, path: str) -> None:
    repo = _repo(tmp_path)
    branch = "change-" + path.replace("/", "-").replace(".", "-")
    head = _commit(repo.root, branch, lambda root: _touch(root, path))

    result, calls = _run(repo, "phase/ph", head)

    selected = ("tests/test_phase.py", "tests/test_store_guard.py")
    assert result.output["files"] == list(selected)
    assert _pytest_files(calls) == selected
    assert _reduced(result) == [(path, "no-test", 0)]


def test_new_python_file_named_by_a_test_selects_that_test(tmp_path: Path) -> None:
    repo = _repo(tmp_path)

    def write(root: Path) -> None:
        _write(root / "pkg" / "telemetry.py", "VALUE = 1\n")
        _write(
            root / "tests" / "test_telemetry.py",
            "from pkg.telemetry import VALUE\n\ndef test_value():\n    assert VALUE == 1\n",
        )

    head = _commit(repo.root, "add-telemetry", write)

    result, _calls = _run(repo, "phase/ph", head)

    files = result.output["files"]
    assert isinstance(files, list)
    assert "tests/test_telemetry.py" in files


def test_unmapped_data_named_by_a_test_selects_that_test(tmp_path: Path) -> None:
    repo = _repo(tmp_path)

    def write(root: Path) -> None:
        _write(root / "pkg" / "briefs" / "intro.md", "brief\n")
        _write(
            root / "tests" / "test_brief.py",
            "def test_brief():\n    assert open('pkg/briefs/intro.md').read()\n",
        )

    head = _commit(repo.root, "add-brief", write)

    result, _calls = _run(repo, "phase/ph", head)

    files = result.output["files"]
    assert isinstance(files, list)
    assert "tests/test_brief.py" in files


def test_missing_map_fails_and_names_fetch(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    head = _commit(repo.root, "change-app", lambda root: _write(root / "app.py", "x = 2\n"))

    with pytest.raises(CoverageMapError, match=r"orchestra coverage-map fetch"):
        _run(repo, "phase/ph", head, map_path=tmp_path / "missing.json")


def test_malformed_map_fails_and_names_the_file(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    head = _commit(repo.root, "change-app", lambda root: _write(root / "app.py", "x = 2\n"))
    broken = tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")

    with pytest.raises(CoverageMapError, match=r"broken\.json"):
        _run(repo, "phase/ph", head, map_path=broken)


def _advance_base(repo: Repo, days: int) -> None:
    _git(repo.root, "checkout", "-q", "main")
    _write(repo.root / "later.txt", "later\n")
    _git(repo.root, "add", "later.txt")
    with patch.dict(os.environ, _dated(_BUILT_AT + days * _DAY)):
        _git(repo.root, "commit", "-qm", "later")
    _git(repo.root, "checkout", "-q", "phase/ph")


def test_map_far_behind_the_base_fails_and_names_fetch_and_build(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    head = _commit(repo.root, "change-app", lambda root: _write(root / "app.py", "x = 2\n"))
    _advance_base(repo, 15)

    with pytest.raises(
        CoverageMapError, match=r"15 days behind main.*coverage-map fetch.*coverage-map build --out"
    ):
        _run(repo, "phase/ph", head)


def test_map_at_the_limit_behind_the_base_is_accepted(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    head = _commit(repo.root, "change-app", lambda root: _write(root / "app.py", "x = 2\n"))
    _advance_base(repo, 14)

    _result, _ = _run(repo, "phase/ph", head)


def test_a_quiet_base_does_not_age_the_map(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    head = _commit(repo.root, "change-app", lambda root: _write(root / "app.py", "x = 2\n"))

    _result, _ = _run(repo, "phase/ph", head)


def test_a_map_commit_missing_from_the_clone_names_the_base(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    head = _commit(repo.root, "change-app", lambda root: _write(root / "app.py", "x = 2\n"))
    foreign = tmp_path / "foreign.json"
    foreign.write_text(
        json.dumps({"schema_version": 1, "commit": "b" * 40, "entries": {"app.py": ["t.py"]}}),
        encoding="utf-8",
    )

    with pytest.raises(CoverageMapError, match=r"not in this clone; fetch main"):
        _run(repo, "phase/ph", head, map_path=foreign)


@pytest.mark.parametrize(
    "path",
    ["pkg/schemas/thing.json", "pkg/conductor/briefs/sections/intro.md", "pkg/data.toml"],
)
def test_unmapped_data_inside_a_source_root_selects_the_nearest_mapped_tests(
    tmp_path: Path, path: str
) -> None:
    repo = _repo(tmp_path)
    _map_sources(repo, {"pkg/core.py": ["tests/test_app.py"]})
    branch = "change-" + path.replace("/", "-").replace(".", "-")
    head = _commit(repo.root, branch, lambda root: _touch(root, path))

    result, calls = _run(repo, "phase/ph", head)

    assert "tests/test_app.py" in _pytest_files(calls)
    assert _reduced(result) == [(path, "unmapped-path", 1)]


def test_unresolvable_base_fails(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    head = _commit(repo.root, "change-app", lambda root: _write(root / "app.py", "x = 2\n"))
    config = replace(
        repo.config,
        verify_config={PLUGIN_ID: {**repo.config.verify_config[PLUGIN_ID], "base": "nowhere"}},
    )

    with pytest.raises(ValueError, match=r"nowhere"):
        ImpactedPlugin(run=lambda _root, _argv: RunResult(0), map_path=repo.map_path).run(
            config,
            PluginContext(
                root=repo.root,
                stage="task",
                revision=head,
                kind="deliver",
                domain="general",
                base_revision="phase/ph",
                phase_head=head,
            ),
        )


def test_no_impacted_files_does_not_run_pytest(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    table = {**repo.config.verify_config[PLUGIN_ID], "always": []}
    bare = replace(repo.config, verify_config={PLUGIN_ID: table})

    calls: list[list[str]] = []

    def fake(_root: Path, argv: Sequence[str]) -> RunResult:
        calls.append(list(argv))
        return RunResult(0)

    result = ImpactedPlugin(run=fake, map_path=repo.map_path).run(
        bare,
        PluginContext(
            root=repo.root,
            stage="task",
            revision=repo.main,
            kind="deliver",
            domain="general",
            base_revision="main",
            phase_head=repo.main,
        ),
    )

    assert result.verdict == "pass"
    assert result.output["files"] == []
    assert calls == []


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("base", "", r"\.base"),
        ("full_suite", ["test-canon", "ghost"], r"ghost"),
        ("full_suite", [], r"full_suite"),
        ("source_roots", [], r"source_roots"),
        ("source_roots", ["/abs"], r"relative"),
        ("source_roots", ["../up"], r"relative"),
        ("max_map_age_days", 0, r"max_map_age_days"),
        ("batches", [], r"batches"),
    ],
)
def test_invalid_settings_are_rejected(
    tmp_path: Path, key: str, value: object, message: str
) -> None:
    repo = _repo(tmp_path)
    table = {**repo.config.verify_config[PLUGIN_ID], key: value}
    broken = replace(repo.config, verify_config={PLUGIN_ID: table})

    with pytest.raises(ValueError, match=message):
        ImpactedPlugin().validate_config(broken)


@pytest.mark.parametrize(
    "key", ["base", "full_suite", "source_roots", "max_map_age_days", "batches"]
)
def test_a_missing_setting_is_rejected_without_a_default(tmp_path: Path, key: str) -> None:
    repo = _repo(tmp_path)
    table = {k: v for k, v in repo.config.verify_config[PLUGIN_ID].items() if k != key}
    broken = replace(repo.config, verify_config={PLUGIN_ID: table})

    with pytest.raises(ValueError, match=rf"\.{key} is required"):
        ImpactedPlugin().validate_config(broken)


def test_always_must_be_a_list_of_globs(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    broken = replace(repo.config, verify_config={PLUGIN_ID: {"always": "tests"}})

    with pytest.raises(ValueError, match=r"\[verify\.test-impacted\]\.always"):
        ImpactedPlugin().validate_config(broken)


def test_the_repository_config_does_not_treat_test_fixtures_as_source() -> None:
    config = load_project_config(Path(__file__).resolve().parents[2])
    roots = source_roots(config)
    for path in ("tests/fixtures/gate_terms_main.json", "tests/component_layout_pins.txt"):
        assert not can_load_tests(path, roots)
    assert can_load_tests("orchestra/data/schema.json", roots)
    assert not can_load_tests("README.md", roots)
    assert config.checks["test-impacted"].timeout >= 3600


def test_impacted_command_does_not_inherit_the_worker_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(pinned_code.PIN_ENV, str(tmp_path / "pinned"))
    command = f'test -z "${{{pinned_code.PIN_ENV}+set}}"'

    result = run_argv(tmp_path, ["sh", "-c", command])

    assert result.code == 0, result.stderr
    assert os.environ[pinned_code.PIN_ENV] == str(tmp_path / "pinned")


def test_a_failing_selected_run_keeps_ids_and_output(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    head = _commit(repo.root, "change-app", lambda root: _write(root / "app.py", "x = 2\n"))

    result, _ = _run(repo, "phase/ph", head, code=1)

    assert result.verdict == "fail"
    assert result.output["failed_tests"] == ["tests/test_app.py::test_app"]
    assert "stderr tail" in str(result.output["output_tail"])
    assert "selected: impacted tests exited 1" in str(result.output["summary"])
    assert "tests/test_app.py::test_app" in str(result.output["summary"])


def _two_groups(tmp_path: Path) -> tuple[Repo, str]:
    repo = _repo(tmp_path)
    _write(repo.root / "tests/canon/conftest.py", "")
    _write(repo.root / "tests/canon/test_c.py", "def test_c():\n    pass\n")
    _git(repo.root, "add", "-A")
    _git(repo.root, "commit", "-qm", "canon tests")
    _map_sources(repo, {"app.py": ["tests/test_app.py", "tests/canon/test_c.py"]})
    head = _commit(repo.root, "change-app", lambda root: _write(root / "app.py", "x = 2\n"))
    return repo, head


def test_a_failed_group_keeps_its_failed_files_and_the_files_that_did_not_run(
    tmp_path: Path,
) -> None:
    repo, head = _two_groups(tmp_path)

    result, calls = _run(repo, "phase/ph", head, code=1)

    assert len(calls) == 1
    files, not_run = result.output["files"], result.output["not_run_files"]
    assert isinstance(files, list) and isinstance(not_run, list)
    assert result.output["failed_files"] == ["tests/test_app.py"]
    assert not_run == ["tests/canon/test_c.py"]


@pytest.mark.parametrize("code", [2, 3])
def test_a_broken_group_keeps_all_its_files_as_failed(tmp_path: Path, code: int) -> None:
    repo = _repo(tmp_path)
    head = _commit(repo.root, "change-app", lambda root: _write(root / "app.py", "x = 2\n"))

    result, _calls = _run(repo, "phase/ph", head, code=code)

    assert result.output["failed_files"] == result.output["files"]


def _earlier(result: TechniqueResult, revision: str) -> EarlierResult:
    return EarlierResult("run-1", revision, result.output)


def test_a_run_after_a_repair_selects_only_what_the_repair_affects(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    first = _commit(repo.root, "work", lambda root: _write(root / "app.py", "x = 2\n"))
    before, _calls = _run(repo, "phase/ph", first)
    _write(repo.root / "notes.md", "repair\n")
    _git(repo.root, "commit", "-qam", "repair")
    head = _git(repo.root, "rev-parse", "HEAD")

    result, calls = _run(repo, "phase/ph", head, earlier=_earlier(before, first))

    assert _pytest_files(calls) == ("tests/test_notes.py", "tests/test_store_guard.py")
    assert result.output["earlier"] == {"revision": first, "check_run": "run-1"}


@pytest.mark.parametrize(
    ("test_source", "repaired"),
    [
        pytest.param("from pkg import newmod\n", "pkg/newmod.py", id="from-package-import"),
        pytest.param("import pkg.facade\n", "pkg/newmod.py", id="through-unchanged-module"),
        pytest.param("import pkg.facade\n", "pkg/schema.json", id="package-data"),
    ],
)
def test_a_run_after_a_repair_runs_the_phase_tests_that_do_not_name_the_file(
    tmp_path: Path, test_source: str, repaired: str
) -> None:
    repo = _repo(tmp_path)
    _add_to_phase(repo, "pkg/facade.py", "from pkg import newmod\n")

    def work(root: Path) -> None:
        _write(root / repaired, "1\n")
        _write(root / "tests/test_phase.py", test_source)

    first = _commit(repo.root, "work", work)
    before, _calls = _run(repo, "phase/ph", first)
    _write(repo.root / repaired, "2\n")
    _git(repo.root, "commit", "-qam", "repair")
    head = _git(repo.root, "rev-parse", "HEAD")

    result, calls = _run(repo, "phase/ph", head, earlier=_earlier(before, first))

    assert "tests/test_phase.py" in _pytest_files(calls)
    assert "earlier" in result.output


@pytest.mark.parametrize(
    ("files", "repaired"),
    [
        pytest.param({"a.py": "import b\n"}, "b.py", id="changed-caller"),
        pytest.param({"a.py": "import mid\n"}, "b.py", id="through-unchanged-file"),
        pytest.param(
            {"a.py": "from pkg import new\n", "pkg/new.py": "import b\n"},
            "b.py",
            id="through-added-file",
        ),
        pytest.param({"pkg/a.py": "from . import b\n"}, "pkg/b.py", id="relative-import"),
        pytest.param(
            {"a.py": "import importlib\nimportlib.import_module('pkg.b')\n"},
            "pkg/b.py",
            id="module-named-in-text",
        ),
        pytest.param({"a.py": "open('pkg/schema.json')\n"}, "pkg/schema.json", id="data-file"),
    ],
)
def test_a_run_after_a_repair_selects_the_tests_of_phase_files_that_load_it(
    tmp_path: Path, files: dict[str, str], repaired: str
) -> None:
    repo = _repo(tmp_path)
    caller = next(iter(files))
    with patch.dict(os.environ, _dated(_BUILT_AT)):
        _add_to_phase(repo, caller, "x = 1\n")
        _add_to_phase(repo, "mid.py", "import b\n")
        _add_to_phase(repo, repaired, "1\n")
        _add_to_phase(repo, "other.py", "x = 1\n")
        for name in ("test_caller", "test_repaired", "test_other"):
            _add_to_phase(repo, f"tests/{name}.py", "def test_it():\n    pass\n")
    _git(repo.root, "branch", "-f", "main", "phase/ph")
    _map_sources(
        repo,
        {
            caller: ["tests/test_caller.py"],
            repaired: ["tests/test_repaired.py"],
            "other.py": ["tests/test_other.py"],
        },
    )

    def work(root: Path) -> None:
        for path, text in files.items():
            _write(root / path, text)
        _write(root / "other.py", "x = 2\n")

    first = _commit(repo.root, "work", work)
    before, _calls = _run(repo, "phase/ph", first)
    _write(repo.root / repaired, "2\n")
    _git(repo.root, "commit", "-qam", "repair")
    head = _git(repo.root, "rev-parse", "HEAD")

    result, calls = _run(repo, "phase/ph", head, earlier=_earlier(before, first))

    assert "earlier" in result.output
    assert "tests/test_caller.py" in _pytest_files(calls)
    assert "tests/test_repaired.py" in _pytest_files(calls)
    assert "tests/test_other.py" not in _pytest_files(calls)


def test_a_run_after_a_repair_fails_when_it_cannot_read_imports(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    first = _commit(repo.root, "work", lambda root: _write(root / "app.py", "x = 2\n"))
    before, _calls = _run(repo, "phase/ph", first)
    _write(repo.root / "app.py", "def (\n")
    _git(repo.root, "commit", "-qam", "repair")
    head = _git(repo.root, "rev-parse", "HEAD")

    with pytest.raises(ValueError, match=r"cannot read the imports of app\.py"):
        _run(repo, "phase/ph", head, earlier=_earlier(before, first))


def test_a_run_after_a_failure_runs_the_failed_and_unrun_files_again(tmp_path: Path) -> None:
    repo, first = _two_groups(tmp_path)
    before, _calls = _run(repo, "phase/ph", first, code=1)
    _write(repo.root / "notes.md", "repair\n")
    _git(repo.root, "commit", "-qam", "repair")
    head = _git(repo.root, "rev-parse", "HEAD")

    result, _calls = _run(repo, "phase/ph", head, earlier=_earlier(before, first))

    files = result.output["files"]
    assert isinstance(files, list)
    assert {"tests/test_app.py", "tests/canon/test_c.py"} <= set(files)


@pytest.mark.parametrize("broken", ["incomplete", "definition", "merge-base"])
def test_an_unusable_earlier_result_selects_the_whole_phase_diff(
    tmp_path: Path, broken: str
) -> None:
    repo = _repo(tmp_path)
    first = _commit(repo.root, "work", lambda root: _write(root / "app.py", "x = 2\n"))
    before, _calls = _run(repo, "phase/ph", first)
    output = dict(before.output)
    if broken == "incomplete":
        del output["not_run_files"]
    elif broken == "definition":
        output["definition_digest"] = "other"
    else:
        output["merge_base"] = repo.main

    result, calls = _run(repo, "phase/ph", first, earlier=EarlierResult("run-1", first, output))

    assert _pytest_files(calls) == _MAPPED
    assert "earlier" not in result.output


def _without_tests_as_source(repo: Repo) -> Repo:
    table = {**repo.config.verify_config[PLUGIN_ID], "source_roots": ["pkg"]}
    return Repo(
        repo.root,
        replace(repo.config, verify_config={PLUGIN_ID: table}),
        repo.map_path,
        repo.main,
    )


def test_unmapped_fixture_runs_the_tests_in_its_batch_tree(tmp_path: Path) -> None:
    repo = _without_tests_as_source(_repo(tmp_path))
    head = _commit(
        repo.root,
        "change-fixture",
        lambda root: _touch(root, "tests/fixtures/gate_terms.json"),
    )

    result, calls = _run(repo, "phase/ph", head)

    selected = (
        "tests/test_app.py",
        "tests/test_notes.py",
        "tests/test_phase.py",
        "tests/test_store_guard.py",
    )
    assert result.output["files"] == list(selected)
    assert _pytest_files(calls) == selected


def test_unmapped_fixture_runs_the_test_files_in_its_own_directory(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _git(repo.root, "checkout", "-q", "main")
    _write(repo.root / "tests" / "fixtures" / "test_gate.py", "def test_gate():\n    assert True\n")
    _git(repo.root, "add", "tests/fixtures/test_gate.py")
    _git(repo.root, "commit", "-qm", "fixture test")
    main = _git(repo.root, "rev-parse", "HEAD")
    repo.map_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "commit": main,
                "entries": {
                    "app.py": ["tests/test_app.py"],
                    "notes.md": ["tests/test_notes.py"],
                },
            }
        ),
        encoding="utf-8",
    )
    _git(repo.root, "checkout", "-q", "-B", "phase/ph", main)
    _write(repo.root / "tests" / "test_phase.py", "def test_phase():\n    assert True\n")
    _git(repo.root, "add", "tests/test_phase.py")
    _git(repo.root, "commit", "-qm", "phase test")
    repo = _without_tests_as_source(Repo(repo.root, repo.config, repo.map_path, main))
    head = _commit(
        repo.root,
        "change-local-fixture",
        lambda root: _touch(root, "tests/fixtures/gate_terms.json"),
    )

    result, calls = _run(repo, "phase/ph", head)

    selected = (
        "tests/fixtures/test_gate.py",
        "tests/test_phase.py",
        "tests/test_store_guard.py",
    )
    assert result.output["files"] == list(selected)
    assert _pytest_files(calls) == selected


def test_fixture_selection_skips_pytest_excluded_directories(tmp_path: Path) -> None:
    repo = _without_tests_as_source(_repo(tmp_path, nested_fixture=True))
    head = _commit(
        repo.root,
        "change-golden",
        lambda root: _touch(root, "tests/fixtures/cli_golden/canon.json"),
    )
    result, calls = _run(repo, "phase/ph", head)

    selected = tuple(sorted((*_MAPPED, "tests/test_notes.py")))
    assert result.output["files"] == list(selected)
    assert _pytest_files(calls) == selected


def test_explicit_coverage_survives_pytest_directory_exclusions(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _write(repo.root / "pytest.ini", "[pytest]\nnorecursedirs = tests\n")
    _git(repo.root, "add", "pytest.ini")
    _git(repo.root, "commit", "-qm", "exclude implicit test discovery")
    head = _commit(repo.root, "source", lambda root: _touch(root, "app.py"))
    _result, calls = _run(repo, "phase/ph", head)

    assert _pytest_files(calls) == _MAPPED


def _report_path(argv: Sequence[str]) -> Path:
    for arg in argv:
        if arg.startswith("--junitxml="):
            return Path(arg.split("=", 1)[1])
    raise AssertionError("runner did not pass a junit report")


def test_a_junit_report_becomes_pytest_node_ids(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    head = _commit(repo.root, "change-app", lambda root: _write(root / "app.py", "x = 2\n"))

    def fake(_root: Path, argv: Sequence[str]) -> RunResult:
        _report_path(argv).write_text(
            """\
<testsuite>
  <testcase classname="tests.test_app" name="test_app">
    <failure message="assert False">failed</failure>
  </testcase>
  <testcase classname="tests.test_app.TestApp" name="test_method">
    <error message="boom">error</error>
  </testcase>
</testsuite>
""",
            encoding="utf-8",
        )
        return RunResult(1, "1 failed\n", "")

    result = ImpactedPlugin(run=fake, map_path=repo.map_path).run(
        repo.config,
        PluginContext(
            root=repo.root,
            stage="task",
            revision=head,
            kind="deliver",
            domain="general",
            base_revision="phase/ph",
            phase_head=head,
        ),
    )

    assert result.verdict == "fail"
    assert result.output["failed_tests"] == [
        "tests/test_app.py::test_app",
        "tests/test_app.py::TestApp::test_method",
    ]


def test_a_malformed_junit_report_fails_loudly(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    head = _commit(repo.root, "change-app", lambda root: _write(root / "app.py", "x = 2\n"))

    def fake(_root: Path, argv: Sequence[str]) -> RunResult:
        _report_path(argv).write_text("<not-xml", encoding="utf-8")
        return RunResult(1, "", "")

    with pytest.raises(ValueError, match="not valid XML"):
        ImpactedPlugin(run=fake, map_path=repo.map_path).run(
            repo.config,
            PluginContext(
                root=repo.root,
                stage="task",
                revision=head,
                kind="deliver",
                domain="general",
                base_revision="phase/ph",
                phase_head=head,
            ),
        )


def test_the_failure_summary_caps_the_failed_id_list(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    head = _commit(repo.root, "change-app", lambda root: _write(root / "app.py", "x = 2\n"))
    failed = [f"tests/test_app.py::test_app[case {index}]" for index in range(12)]

    def fake(_root: Path, argv: Sequence[str]) -> RunResult:
        del argv
        return RunResult(1, "\n".join(f"FAILED {item}" for item in failed), "")

    result = ImpactedPlugin(run=fake, map_path=repo.map_path).run(
        repo.config,
        PluginContext(
            root=repo.root,
            stage="task",
            revision=head,
            kind="deliver",
            domain="general",
            base_revision="phase/ph",
            phase_head=head,
        ),
    )

    summary = str(result.output["summary"])
    listed = summary.split("; ", 2)[1]
    assert result.output["failed_tests"] == failed
    assert listed == "failed: " + ", ".join(failed[:10]) + ", and 2 more"


def test_selected_runs_split_by_batch_confcutdir_and_conftest_groups(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    config_text = _CONFIG.replace(
        'runner = ["python", "-m", "pytest", "{tests}", "--junitxml={report}"]',
        'runner = ["python", "-m", "pytest", "--confcutdir=tests/canon", "{tests}", "--junitxml={report}"]\n\n'
        "[verify.meta]\n"
        'runner = ["python", "-m", "pytest", "-p", "no:cacheprovider", "{tests}", "--junitxml={report}"]',
    ).replace(
        'batches = [["tests"]]',
        'batches = [\n  ["--confcutdir=tests/canon", "tests/canon"],\n  ["--confcutdir=tests/tuner", "tests/tuner"],\n  ["tests"],\n]',
    )
    _write(repo.root / "orchestra.toml", config_text)
    _write(repo.root / "tests" / "__init__.py", "")
    _write(repo.root / "tests" / "conftest.py", "ROOT = True\n")
    _write(repo.root / "tests" / "canon" / "conftest.py", "CANON = True\n")
    _write(repo.root / "tests" / "canon" / "test_canon_cfg.py", "def test_c():\n    assert True\n")
    _write(repo.root / "tests" / "tuner" / "conftest.py", "TUNER = True\n")
    _write(repo.root / "tests" / "tuner" / "test_tuner_cfg.py", "def test_t():\n    assert True\n")
    _write(repo.root / "tests" / "interfaces" / "conftest.py", "IFACE = True\n")
    _write(repo.root / "tests" / "interfaces" / "test_iface.py", "def test_i():\n    assert True\n")
    _git(repo.root, "add", "-A")
    _git(repo.root, "commit", "-qm", "multi-conftest setup")
    base = _git(repo.root, "rev-parse", "HEAD")
    _git(repo.root, "checkout", "-q", "-B", "task-multi", base)
    _write(repo.root / "app.py", "x = 3\n")
    _git(repo.root, "add", "-A")
    _git(repo.root, "commit", "-qm", "change app")
    head = _git(repo.root, "rev-parse", "HEAD")

    multi_map = tmp_path / "multi-map.json"
    multi_map.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "commit": repo.main,
                "entries": {
                    "app.py": [
                        "tests/canon/test_canon_cfg.py",
                        "tests/tuner/test_tuner_cfg.py",
                        "tests/interfaces/test_iface.py",
                        "tests/test_app.py",
                    ],
                },
            }
        ),
        encoding="utf-8",
    )
    updated = Repo(repo.root, load_project_config(repo.root), multi_map, repo.main)

    result, calls = _run(updated, base, head, map_path=multi_map)

    assert result.verdict == "pass"
    assert len(calls) == 4
    by_files = {tuple(arg for arg in argv if arg.endswith(".py")): argv for argv in calls}
    canon_argv = by_files[("tests/canon/test_canon_cfg.py",)]
    assert "--confcutdir=tests/canon" in canon_argv
    assert "-p" in canon_argv and "no:cacheprovider" in canon_argv
    tuner_argv = by_files[("tests/tuner/test_tuner_cfg.py",)]
    assert "--confcutdir=tests/tuner" in tuner_argv
    iface_argv = by_files[("tests/interfaces/test_iface.py",)]
    assert not any(arg.startswith("--confcutdir") for arg in iface_argv)
    root_group = next(argv for files, argv in by_files.items() if "tests/test_app.py" in files)
    assert not any(arg.startswith("--confcutdir") for arg in root_group)


def test_selected_stops_on_first_failing_group(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    config_text = _CONFIG.replace(
        'batches = [["tests"]]',
        'batches = [\n  ["--confcutdir=tests/canon", "tests/canon"],\n  ["tests"],\n]',
    )
    _write(repo.root / "orchestra.toml", config_text)
    _write(repo.root / "tests" / "canon" / "conftest.py", "")
    _write(repo.root / "tests" / "canon" / "test_c.py", "def test_c():\n    assert True\n")
    _git(repo.root, "add", "-A")
    _git(repo.root, "commit", "-qm", "setup")
    base = _git(repo.root, "rev-parse", "HEAD")
    _git(repo.root, "checkout", "-q", "-B", "task-fail", base)
    _write(repo.root / "app.py", "x = 4\n")
    _git(repo.root, "add", "-A")
    _git(repo.root, "commit", "-qm", "change")
    head = _git(repo.root, "rev-parse", "HEAD")

    fail_map = tmp_path / "fail-map.json"
    fail_map.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "commit": repo.main,
                "entries": {"app.py": ["tests/canon/test_c.py", "tests/test_app.py"]},
            }
        ),
        encoding="utf-8",
    )
    updated = Repo(repo.root, load_project_config(repo.root), fail_map, repo.main)
    calls: list[list[str]] = []

    def fake(_root: Path, argv: Sequence[str]) -> RunResult:
        calls.append(list(argv))
        return RunResult(1, "FAILED tests/canon/test_c.py::test_c\n", "")

    result = ImpactedPlugin(run=fake, map_path=fail_map).run(
        updated.config,
        PluginContext(
            root=updated.root,
            stage="task",
            revision=head,
            kind="deliver",
            domain="general",
            base_revision=base,
            phase_head=head,
        ),
    )

    assert result.verdict == "fail"
    assert result.output["exit_code"] == 1
    assert result.output["failed_tests"] == ["tests/canon/test_c.py::test_c"]
    assert len(calls) == 1
