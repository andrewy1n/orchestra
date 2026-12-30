from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from orchestra.cli import main
from orchestra.conductor.landing import ci_parity
from orchestra.config.project_config import ProjectConfigError

CONFIG = """
[verify.unit]
runner = ["true", "{tests}", "{report}"]

[ci]
workflow = "ci.yml"
python = "3.11"
"""


def _nothing(workflow: Path) -> None:
    pass


def _directory(workflow: Path) -> None:
    workflow.mkdir()


def _text(content: str) -> Callable[[Path], None]:
    def write(workflow: Path) -> None:
        workflow.write_text(content, encoding="utf-8")

    return write


@pytest.mark.parametrize(
    ("damage", "cause"),
    [
        pytest.param(_nothing, "No such file or directory", id="missing"),
        pytest.param(_directory, "Is a directory", id="directory"),
        pytest.param(_text("jobs: [unclosed\n"), "while parsing", id="invalid-yaml"),
        pytest.param(_text("- a\n"), "workflow is not a mapping", id="not-a-mapping"),
        pytest.param(_text("jobs: 5\n"), "jobs is not a mapping", id="jobs-not-a-mapping"),
        pytest.param(
            _text("jobs:\n  a:\n    steps: 5\n"),
            "steps of job a is not a list",
            id="steps-not-a-list",
        ),
    ],
)
def test_parity_command_prints_why_the_workflow_cannot_be_read_and_fails(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    damage: Callable[[Path], None],
    cause: str,
) -> None:
    (tmp_path / "orchestra.toml").write_text(CONFIG, encoding="utf-8")
    damage(tmp_path / "ci.yml")

    code = main(["levels", "parity", "--cwd", str(tmp_path)])

    captured = capsys.readouterr()
    assert code == 2, captured.out + captured.err
    assert captured.out == ""
    assert captured.err.startswith("orchestra levels parity: "), captured.err
    assert cause in captured.err


def test_parity_problems_raise_on_a_missing_project_config(tmp_path: Path) -> None:
    with pytest.raises(ProjectConfigError, match="required project config is missing"):
        ci_parity.problems(tmp_path)
