from pathlib import Path

import pytest

from orchestra.config import project_config
from orchestra.config.project_config import (
    ProjectConfigError,
    load_project_config,
)

BASE = """
[verify.unit]
runner = ["pytest", "{tests}", "{report}"]
"""

CHECK = '[checks.c]\nkind = "static"\ncommand = "true"\n'


def load(tmp_path: Path, extra: str) -> project_config.ProjectConfig:
    (tmp_path / "orchestra.toml").write_text(BASE + extra, encoding="utf-8")
    return load_project_config(tmp_path)


def fails(tmp_path: Path, extra: str) -> str:
    with pytest.raises(ProjectConfigError) as info:
        load(tmp_path, extra)
    return str(info.value)


def test_check_scope_defaults_to_empty_meaning_whole_repo(tmp_path: Path) -> None:
    config = load(tmp_path, CHECK)
    assert config.checks["c"].scope == ()


def test_check_scope_parses_path_globs_in_order(tmp_path: Path) -> None:
    config = load(tmp_path, CHECK + 'scope = ["orchestra/**/*.py", "tests/canon/*"]\n')
    assert config.checks["c"].scope == ("orchestra/**/*.py", "tests/canon/*")


def test_check_scope_non_list_is_rejected_naming_the_check(tmp_path: Path) -> None:
    message = fails(tmp_path, CHECK + 'scope = "orchestra/**"\n')
    assert "c" in message
    assert "scope" in message


def test_check_scope_empty_string_is_rejected_naming_the_check(
    tmp_path: Path,
) -> None:
    message = fails(tmp_path, CHECK + 'scope = ["orchestra/**", ""]\n')
    assert "c" in message
    assert "scope" in message


def test_check_deterministic_defaults_to_false(tmp_path: Path) -> None:
    config = load(tmp_path, CHECK)
    assert config.checks["c"].deterministic is False


def test_check_deterministic_parses_true(tmp_path: Path) -> None:
    config = load(tmp_path, CHECK + "deterministic = true\n")
    assert config.checks["c"].deterministic is True


def test_check_deterministic_non_bool_is_rejected_naming_the_check(
    tmp_path: Path,
) -> None:
    message = fails(tmp_path, CHECK + 'deterministic = "yes"\n')
    assert "c" in message
    assert "deterministic" in message
