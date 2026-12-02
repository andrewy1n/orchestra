from pathlib import Path

import pytest

from orchestra.conductor.landing.ci_checks import CheckList, CheckListError, load_checks

GOOD = """
python = "3.10"

[[check]]
name = "ruff-check"
command = "uvx ruff@0.13.1 check ."

[[check]]
name = "types"
command = "uv run basedpyright"
"""

NO_PYTHON = """
[[check]]
name = "types"
command = "uv run basedpyright"
"""

EMPTY_LIST = """
python = "3.10"
"""

DUPLICATE_NAME = """
python = "3.10"

[[check]]
name = "types"
command = "uv run basedpyright"

[[check]]
name = "types"
command = "uvx ruff@0.13.1 check ."
"""

EMPTY_COMMAND = """
python = "3.10"

[[check]]
name = "types"
command = "  "
"""


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "ci-checks.toml"
    path.write_text(text)
    return path


def test_check_list_loads_and_rejects_bad_files_good_file(tmp_path: Path) -> None:
    loaded = load_checks(write(tmp_path, GOOD))
    assert isinstance(loaded, CheckList)
    assert loaded.python == "3.10"
    assert [(c.name, c.command) for c in loaded.checks] == [
        ("ruff-check", "uvx ruff@0.13.1 check ."),
        ("types", "uv run basedpyright"),
    ]


def test_check_list_loads_and_rejects_bad_files_missing_file(tmp_path: Path) -> None:
    with pytest.raises(CheckListError):
        load_checks(tmp_path / "absent.toml")


@pytest.mark.parametrize(
    "text",
    [NO_PYTHON, EMPTY_LIST, DUPLICATE_NAME, EMPTY_COMMAND],
    ids=["missing-python", "empty-list", "duplicate-name", "empty-command"],
)
def test_check_list_loads_and_rejects_bad_files_bad_content(tmp_path: Path, text: str) -> None:
    with pytest.raises(CheckListError):
        load_checks(write(tmp_path, text))
