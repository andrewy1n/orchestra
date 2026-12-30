import json
from pathlib import Path

import pytest

from orchestra.cli import main
from orchestra.conductor.landing import ci_parity
from orchestra.config.project_config import ProjectConfigError

PYTHON = "3.11"

WORKFLOW = """
name: ci
jobs:
  checks:
    steps:
      - uses: astral-sh/setup-uv@v6
        with:
          python-version: "{python}"
      - run: uv sync --locked --group dev
      - run: uvx ruff@0.13.1 check .
{extra}
"""

CONFIG = """
[verify.unit]
runner = ["pytest", "{{tests}}", "--junitxml={{report}}"]

[land]
adapter = "github-pr"
merge = "human"

[checks.ruff-check]
kind = "static"
command = "uvx ruff@0.13.1 check ."

[checks.types]
kind = "static"
command = "uv run basedpyright"

[checks.suite]
kind = "dynamic"
command = "uv run pytest"

[checks.judge]
kind = "human"
plugin = "review"

[levels.land]
trigger = "land"
budget = 600
checks = ["ruff-check", "types"]

[ci]
workflow = ".github/workflows/ci.yml"
python = "{python}"
{ci_checks}

[[ci.only]]
run = "uv sync --locked --group dev"
reason = "installs dependencies for a job"
{only}
"""

TYPES_STEP = "      - run: uv run basedpyright"


def seed(
    root: Path,
    *,
    steps: str = TYPES_STEP,
    only: str = "",
    ci_checks: str = "",
    ci_python: str = PYTHON,
    workflow_python: str = PYTHON,
) -> Path:
    workflow = root / ".github" / "workflows" / "ci.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text(WORKFLOW.format(python=workflow_python, extra=steps), encoding="utf-8")
    (root / "orchestra.toml").write_text(
        CONFIG.format(python=ci_python, only=only, ci_checks=ci_checks), encoding="utf-8"
    )
    return root


def test_matching_workflow_has_no_problems(tmp_path: Path) -> None:
    assert ci_parity.problems(seed(tmp_path)) == []


def test_land_catalog_command_missing_from_workflow_fails(tmp_path: Path) -> None:
    found = ci_parity.problems(seed(tmp_path, steps=""))
    assert any("uv run basedpyright" in line for line in found)


def test_ci_check_missing_from_workflow_fails(tmp_path: Path) -> None:
    found = ci_parity.problems(seed(tmp_path, ci_checks='checks = ["suite"]'))
    assert found == ["ci check command has no CI run line: uv run pytest"]


def test_ci_check_covers_its_run_line_outside_the_land_level(tmp_path: Path) -> None:
    steps = TYPES_STEP + "\n      - run: uv run pytest"
    assert ci_parity.problems(seed(tmp_path, steps=steps, ci_checks='checks = ["suite"]')) == []


@pytest.mark.parametrize(
    ("name", "message"), [("ghost", "unknown check: ghost"), ("judge", "no command: judge")]
)
def test_ci_checks_must_name_command_checks(tmp_path: Path, name: str, message: str) -> None:
    with pytest.raises(ProjectConfigError, match=message):
        ci_parity.problems(seed(tmp_path, ci_checks=f'checks = ["{name}"]'))


def test_unlisted_run_line_fails(tmp_path: Path) -> None:
    steps = TYPES_STEP + "\n      - run: echo surprise"
    found = ci_parity.problems(seed(tmp_path, steps=steps))
    assert any("echo surprise" in line for line in found)


def test_named_ci_only_run_line_is_allowed(tmp_path: Path) -> None:
    steps = TYPES_STEP + "\n      - run: npm run e2e"
    only = '[[ci.only]]\nrun = "npm run e2e"\nreason = "browser job runs only in CI"\n'
    assert ci_parity.problems(seed(tmp_path, steps=steps, only=only)) == []


def test_ci_only_exception_reason_missing_fails(tmp_path: Path) -> None:
    steps = TYPES_STEP + "\n      - run: npm run e2e"
    only = '[[ci.only]]\nrun = "npm run e2e"\n'
    with pytest.raises(ProjectConfigError, match="reason"):
        ci_parity.problems(seed(tmp_path, steps=steps, only=only))


def test_stale_exception_matching_no_run_line_fails(tmp_path: Path) -> None:
    only = '[[ci.only]]\nrun = "npm run gone"\nreason = "old job"\n'
    found = ci_parity.problems(seed(tmp_path, only=only))
    assert any("npm run gone" in line for line in found)


def test_python_version_mismatch_fails(tmp_path: Path) -> None:
    found = ci_parity.problems(seed(tmp_path, workflow_python="3.12"))
    assert any("3.12" in line and PYTHON in line for line in found)


def test_parity_command_exit_code_follows_problems(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = seed(tmp_path, steps="")
    assert main(["levels", "parity", "--cwd", str(root)]) == 1
    document = json.loads(capsys.readouterr().out)
    assert document["ok"] is False
    assert any("uv run basedpyright" in line for line in document["problems"])
