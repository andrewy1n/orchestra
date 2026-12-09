from __future__ import annotations

from pathlib import Path

import pytest

from orchestra.tools import Git
from orchestra.tuner.meta.testroots import is_test_module, is_test_path
from orchestra.tuner.meta.testroots import test_roots as read_roots


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    root = tmp_path / "repo"
    root.mkdir(parents=True)
    git = Git(root)
    assert git.run("init", "-q", "-b", "main").returncode == 0
    for name, text in files.items():
        (root / name).write_text(text, encoding="utf-8")
    assert git.run("add", "-A").returncode == 0
    commit = git.run(
        "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "x"
    )
    assert commit.returncode == 0
    return root


def test_roots_default_to_tests_without_pytest_configuration(tmp_path: Path) -> None:
    assert read_roots(_repo(tmp_path, {"a.txt": "x"}), "HEAD") == ("tests",)


def test_roots_read_pytest_ini_testpaths(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"pytest.ini": "[pytest]\ntestpaths = suite ./more/\n"})
    assert read_roots(root, "HEAD") == ("suite", "more")


def test_roots_read_pyproject_testpaths_list(tmp_path: Path) -> None:
    root = _repo(
        tmp_path, {"pyproject.toml": '[tool.pytest.ini_options]\ntestpaths = ["a", "b/c"]\n'}
    )
    assert read_roots(root, "HEAD") == ("a", "b/c")


def test_roots_read_pyproject_testpaths_string(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"pyproject.toml": '[tool.pytest.ini_options]\ntestpaths = "a b"\n'})
    assert read_roots(root, "HEAD") == ("a", "b")


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("tests/test_a.py", True),
        ("tests/helpers/util.py", True),
        ("tests/conftest.py", True),
        ("tests/data.json", False),
        ("orchestra/tuner/meta/test_scope.py", False),
        ("pkg/test_helpers.py", False),
        ("pkg/thing_test.py", False),
        ("test_top.py", False),
    ],
)
def test_is_test_path_is_limited_to_the_test_roots(path: str, expected: bool) -> None:
    assert is_test_path(path, ("tests",)) is expected


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("tests/test_a.py", True),
        ("tests/a_test.py", True),
        ("tests/helpers/util.py", False),
        ("tests/conftest.py", False),
        ("pkg/test_helpers.py", False),
    ],
)
def test_is_test_module_needs_a_collectable_name_under_a_root(path: str, expected: bool) -> None:
    assert is_test_module(path, ("tests",)) is expected


def test_a_root_may_be_a_glob() -> None:
    assert is_test_path("pkg/tests/test_a.py", ("pkg/*/",))
    assert not is_test_path("other/tests/test_a.py", ("pkg/*/",))


def test_pytest_ini_wins_even_without_testpaths(tmp_path: Path) -> None:
    root = _repo(
        tmp_path,
        {
            "pytest.ini": "[pytest]\naddopts = -q\n",
            "pyproject.toml": '[tool.pytest.ini_options]\ntestpaths = ["other"]\n',
        },
    )
    assert read_roots(root, "HEAD") == ("tests",)


def test_roots_read_a_multi_line_value_and_drop_inline_comments(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"pytest.ini": "[pytest]\ntestpaths =\n    one  # first\n    two\n"})
    assert read_roots(root, "HEAD") == ("one", "two")


def test_roots_fall_back_to_tox_ini_then_setup_cfg(tmp_path: Path) -> None:
    tox = _repo(tmp_path, {"tox.ini": "[pytest]\ntestpaths = viatox\n"})
    assert read_roots(tox, "HEAD") == ("viatox",)
    cfg = _repo(tmp_path / "cfg", {"setup.cfg": "[tool:pytest]\ntestpaths = viacfg\n"})
    assert read_roots(cfg, "HEAD") == ("viacfg",)


def test_an_empty_pytest_ini_still_wins_over_pyproject(tmp_path: Path) -> None:
    root = _repo(
        tmp_path,
        {"pytest.ini": "", "pyproject.toml": '[tool.pytest.ini_options]\ntestpaths = ["other"]\n'},
    )
    assert read_roots(root, "HEAD") == ("tests",)
