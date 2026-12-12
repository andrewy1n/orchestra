"""The test-impacted plugin selects tests from a fixture map and a fake runner."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from orchestra.canon.extensions import resolve_plugin
from orchestra.canon.project_config import ProjectConfig, load_project_config
from orchestra.tools import Git
from orchestra.tuner.plugins.api import PluginContext
from orchestra.tuner.plugins.technique import TechniqueResult
from orchestra.tuner.selection.impacted import PLUGIN_ID, ImpactedPlugin

_CONFIG = """\
[verify.unit]
runner = ["python", "-m", "pytest", "{tests}", "--junitxml={report}"]

[verify.test-impacted]
always = ["tests/test_*_guard.py"]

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

_FULL_SUITE = [
    ["sh", "-c", "echo canon"],
    ["sh", "-c", "echo tuner"],
    ["sh", "-c", "echo orchestra"],
]

_MAPPED = (
    "tests/test_app.py",
    "tests/test_phase.py",
    "tests/test_store_guard.py",
)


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


def _repo(tmp_path: Path) -> Repo:
    root = tmp_path / "project"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "test")
    _write(root / "orchestra.toml", _CONFIG)
    _write(root / "app.py", "x = 1\n")
    _write(root / "notes.md", "notes\n")
    _write(root / "README.md", "readme\n")
    _write(root / "tests" / "test_app.py", "def test_app():\n    assert True\n")
    _write(root / "tests" / "test_notes.py", "def test_notes():\n    assert True\n")
    _write(root / "tests" / "test_store_guard.py", "def test_guard():\n    assert True\n")
    _git(root, "add", "-A")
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
                "commit": "a" * 40,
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
    _write(target, "touched\n")


def _run(
    repo: Repo,
    base: str,
    head: str,
    *,
    map_path: Path | None = None,
    code: int = 0,
) -> tuple[TechniqueResult, list[list[str]]]:
    calls: list[list[str]] = []

    def fake(_root: Path, argv: Sequence[str]) -> int:
        calls.append(list(argv))
        return code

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
        ),
    )
    return result, calls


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
    assert result.output["mode"] == "selected"
    assert result.output["files"] == list(_MAPPED)
    assert _pytest_files(calls) == _MAPPED
    assert calls[0][:5] == ["python", "-m", "pytest", "-n", "auto"]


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
    assert result.output["mode"] == "selected"
    assert result.output["files"] == list(selected)
    assert _pytest_files(calls) == selected


def test_mapped_non_python_file_selects_its_tests(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    head = _commit(repo.root, "change-notes", lambda root: _write(root / "notes.md", "changed\n"))

    result, calls = _run(repo, "phase/ph", head)

    selected = (
        "tests/test_notes.py",
        "tests/test_phase.py",
        "tests/test_store_guard.py",
    )
    assert result.output["mode"] == "selected"
    assert result.output["files"] == list(selected)
    assert _pytest_files(calls) == selected


@pytest.mark.parametrize(
    ("path", "reason"),
    [
        ("unseen.py", "unmapped-path"),
        ("README.md", "unmapped-path"),
        ("orchestra.toml", "suite-wide-change"),
        ("pyproject.toml", "suite-wide-change"),
        ("uv.lock", "suite-wide-change"),
        ("nested/conftest.py", "suite-wide-change"),
    ],
)
def test_unmapped_and_policy_changes_run_the_full_suite(
    tmp_path: Path, path: str, reason: str
) -> None:
    repo = _repo(tmp_path)
    branch = "change-" + path.replace("/", "-").replace(".", "-")
    head = _commit(repo.root, branch, lambda root: _touch(root, path))

    result, calls = _run(repo, "phase/ph", head)

    assert result.verdict == "pass"
    assert result.output["mode"] == "full"
    assert result.output["reason"] == reason
    assert result.output["detail"] == path
    assert calls == _FULL_SUITE


def test_missing_and_unreadable_map_run_the_full_suite(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    head = _commit(repo.root, "change-app", lambda root: _write(root / "app.py", "x = 2\n"))
    missing = tmp_path / "missing.json"
    unreadable = tmp_path / "not-a-file"
    unreadable.mkdir()

    missing_result, missing_calls = _run(repo, "phase/ph", head, map_path=missing)
    unreadable_result, unreadable_calls = _run(repo, "phase/ph", head, map_path=unreadable)

    assert missing_result.output["reason"] == "missing-map"
    assert missing_result.output["detail"] == str(missing)
    assert missing_calls == _FULL_SUITE
    assert unreadable_result.output["reason"] == "unreadable-map"
    assert unreadable_calls == _FULL_SUITE


def test_no_impacted_files_does_not_run_pytest(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    bare = replace(repo.config, verify_config={})

    calls: list[list[str]] = []

    def fake(_root: Path, argv: Sequence[str]) -> int:
        calls.append(list(argv))
        return 0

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


def test_always_must_be_a_list_of_globs(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    broken = replace(repo.config, verify_config={PLUGIN_ID: {"always": "tests"}})

    with pytest.raises(ValueError, match=r"\[verify\.test-impacted\]\.always"):
        ImpactedPlugin().validate_config(broken)
