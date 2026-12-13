"""Keep test modules out of the tests/ root after the layout split."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TESTS = REPO_ROOT / "tests"
SKIPPED_TEST_DIRS = frozenset({"__pycache__", "fixtures"})
CONFCUTDIR_TREES = frozenset({"canon", "tuner"})


def root_test_files(tests_dir: Path) -> list[Path]:
    return sorted(tests_dir.glob("test_*.py"))


def suite_directories(tests_dir: Path) -> list[Path]:
    return sorted(
        path
        for path in tests_dir.iterdir()
        if path.is_dir()
        and path.name not in SKIPPED_TEST_DIRS
        and not path.name.startswith(".")
        and any(path.rglob("test_*.py"))
    )


def collect_directory(repo: Path, directory: Path) -> subprocess.CompletedProcess[str]:
    relative = directory.relative_to(repo).as_posix()
    command = [
        sys.executable,
        "-m",
        "pytest",
        "--collect-only",
        "-q",
        "-p",
        "no:cacheprovider",
        "-o",
        "addopts=",
    ]
    if directory.name in CONFCUTDIR_TREES:
        command.append(f"--confcutdir={relative}")
    command.append(relative)
    return subprocess.run(
        command,
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )


def test_tests_root_has_no_test_modules() -> None:
    assert list(Path("tests").glob("test_*.py")) == []
    assert root_test_files(TESTS) == []


def test_root_test_files_flags_stray_and_allows_support_files(tmp_path: Path) -> None:
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    (tests_dir / "conftest.py").write_text("", encoding="utf-8")
    (tests_dir / "layout_support.py").write_text("", encoding="utf-8")
    stray = tests_dir / "test_stray.py"
    stray.write_text("", encoding="utf-8")
    nested = tests_dir / "guards"
    nested.mkdir()
    (nested / "test_ok.py").write_text("", encoding="utf-8")
    assert root_test_files(tests_dir) == [stray]


@pytest.mark.parametrize("directory", suite_directories(TESTS), ids=lambda path: path.name)
def test_test_directory_collects_cleanly(directory: Path) -> None:
    result = collect_directory(REPO_ROOT, directory)
    output = result.stdout + result.stderr
    assert result.returncode == 0, (
        f"{directory.relative_to(REPO_ROOT)} failed collection:\n{output}"
    )
    assert "ERROR" not in output
    assert any("::" in line for line in result.stdout.splitlines())
