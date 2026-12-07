from __future__ import annotations

from pathlib import Path

import pytest

from orchestra.tuner.profiles.contract import Detection, Repository, Setup, Skip
from orchestra.tuner.profiles.python import PythonDetector

PYTEST_ARGS = ("-m", "pytest", "-o", "junit_family=xunit1", "{tests}", "--junitxml={report}")


def _detect(root: Path, files: dict[str, str], *directories: str) -> Detection:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return PythonDetector().detect(Repository(root, frozenset(files)), directories or ("",))


def _commands(detection: Detection) -> list[tuple[str, str, str]]:
    return [(check.name, check.level, check.command) for check in detection.checks]


def test_a_project_without_tool_config_proposes_nothing(tmp_path: Path) -> None:
    detection = _detect(tmp_path, {"pyproject.toml": '[project]\nname = "x"\n'})

    assert detection.checks == ()
    assert detection.unit_runner == ("python3", *PYTEST_ARGS)


def test_only_configured_tools_are_proposed_with_the_uv_prefix(tmp_path: Path) -> None:
    detection = _detect(
        tmp_path,
        {
            "pyproject.toml": "[tool.ruff]\n[tool.basedpyright]\n",
            "uv.lock": "",
            "tests/test_a.py": "",
        },
    )

    assert _commands(detection) == [
        ("ruff-check", "commit", "uv run ruff check ."),
        ("ruff-format", "commit", "uv run ruff format --check ."),
        ("basedpyright", "task-close", "uv run basedpyright"),
        ("pytest", "phase-verify", "uv run pytest"),
    ]
    assert detection.unit_runner == ("uv", "run", "python", *PYTEST_ARGS)


@pytest.mark.parametrize(
    ("files", "command"),
    [
        ({"mypy.ini": "[mypy]\n"}, "mypy ."),
        ({"setup.cfg": "[mypy]\nfiles = src\n"}, "mypy"),
        ({"pyrightconfig.json": "{}"}, "pyright"),
        ({"pyproject.toml": '[tool.mypy]\npackages = ["a"]\n'}, "mypy"),
    ],
)
def test_each_type_checker_config_selects_its_command(
    tmp_path: Path, files: dict[str, str], command: str
) -> None:
    detection = _detect(tmp_path, {"requirements.txt": "", **files})

    assert [check.command for check in detection.checks] == [command]


def test_a_ruff_file_and_poetry_lock_select_poetry(tmp_path: Path) -> None:
    detection = _detect(tmp_path, {"setup.py": "", "ruff.toml": "", "poetry.lock": ""})

    assert detection.checks[0].command == "poetry run ruff check ."


def test_a_single_nested_uv_project_gets_a_project_runner(tmp_path: Path) -> None:
    detection = _detect(tmp_path, {"api/pyproject.toml": "", "api/uv.lock": ""}, "api")

    assert detection.unit_runner == ("uv", "run", "--project", "api", "python", *PYTEST_ARGS)


def test_a_nested_poetry_project_gets_no_runner(tmp_path: Path) -> None:
    detection = _detect(tmp_path, {"api/pyproject.toml": "", "api/poetry.lock": ""}, "api")

    assert detection.unit_runner is None


def test_several_nested_projects_get_no_runner(tmp_path: Path) -> None:
    files = {"a/pyproject.toml": "[tool.ruff]\n", "b/pyproject.toml": "[tool.ruff]\n"}

    detection = _detect(tmp_path, files, "a", "b")

    assert detection.unit_runner is None
    assert [check.directory for check in detection.checks] == ["a", "a", "b", "b"]


def test_nested_project_tests_do_not_give_the_root_a_pytest_check(tmp_path: Path) -> None:
    files = {"pyproject.toml": "", "api/pyproject.toml": "", "api/test_a.py": ""}

    detection = _detect(tmp_path, files, "", "api")

    assert [(check.name, check.directory) for check in detection.checks] == [("pytest", "api")]


@pytest.mark.parametrize(
    "files", [{"pyproject.toml": "[tool.pytest.ini_options]\n"}, {"pytest.ini": "[pytest]\n"}]
)
def test_pytest_config_without_a_test_file_is_skipped_with_a_reason(
    tmp_path: Path, files: dict[str, str]
) -> None:
    detection = _detect(tmp_path, files)

    assert detection.checks == ()
    assert [skip.reason for skip in detection.skipped] == [
        "python: pytest is configured but no test file is found"
    ]


def test_a_root_project_without_checks_still_gets_the_runner(tmp_path: Path) -> None:
    files = {
        "pyproject.toml": "",
        "uv.lock": "",
        "a/pyproject.toml": "[tool.ruff]\n",
        "b/pyproject.toml": "[tool.ruff]\n",
    }

    detection = _detect(tmp_path, files, "", "a", "b")

    assert detection.unit_runner == ("uv", "run", "python", *PYTEST_ARGS)


def test_a_nested_project_without_checks_still_counts_for_the_runner(tmp_path: Path) -> None:
    files = {"a/pyproject.toml": "[tool.ruff]\n", "b/pyproject.toml": ""}

    detection = _detect(tmp_path, files, "a", "b")

    assert detection.unit_runner is None


def test_a_poetry_project_installs_before_its_checks(tmp_path: Path) -> None:
    files = {"api/pyproject.toml": "[tool.ruff]\n", "api/poetry.lock": ""}

    detection = _detect(tmp_path, files, "api")

    install = "poetry install --no-interaction"
    assert detection.setups == (Setup("python", "api", install, install),)
    assert {check.setup_dir for check in detection.checks} == {"api"}


def test_a_uv_project_needs_no_install_step(tmp_path: Path) -> None:
    detection = _detect(tmp_path, {"pyproject.toml": "[tool.ruff]\n", "uv.lock": ""})

    assert detection.setups == ()


@pytest.mark.parametrize(
    ("files", "directories", "skip"),
    [
        (
            {"a/pyproject.toml": "", "b/pyproject.toml": ""},
            ("a", "b"),
            ("", "python: several projects and none at the root, so no unit runner is chosen"),
        ),
        (
            {"api/pyproject.toml": "", "api/poetry.lock": ""},
            ("api",),
            ("api", "python: the Poetry lock is not at the root, so no unit runner is chosen"),
        ),
    ],
)
def test_a_missing_unit_runner_is_reported_with_its_reason(
    tmp_path: Path,
    files: dict[str, str],
    directories: tuple[str, ...],
    skip: tuple[str, str],
) -> None:
    detection = _detect(tmp_path, files, *directories)

    assert detection.skipped == (Skip(*skip),)
