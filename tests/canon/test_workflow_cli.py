from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from canon_support import make_project

from orchestra.canon.project import Project
from orchestra.cli import main

EFFORT = "workflow-cli-effort"
PHASE_BODY = (
    "## Problem\nMeet the contract.\n"
    "## Requirements\nR1: Preserve the workflow contract.\n"
    "## Approach\nUse the reviewed design.\n"
    "## Exit criteria\nVerify the result.\n"
)


def _project(root: Path) -> tuple[Project, str]:
    project = make_project(root)
    project.create(
        record_type="score:effort",
        subject=EFFORT,
        payload={"goal": "Workflow CLI", "kind": "deliver"},
    )
    phase = project.create(
        record_type="score:phase",
        subject="phase-one",
        payload={"title": "Phase one", "ordinal": 1, "effort": EFFORT, "weight": "light"},
        body=PHASE_BODY,
    )
    return project, phase["id"]


def _invoke(root: Path, capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str, str]:
    try:
        code = main(["workflow", *args, "--store", str(root)])
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
    output = capsys.readouterr()
    return code, output.out, output.err


def test_start_refuses_to_create_a_run(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project, _ = _project(tmp_path)
    code, output, error = _invoke(
        tmp_path,
        capsys,
        "start",
        EFFORT,
        "phase-one",
        "phase",
        "--json",
    )
    assert code == 2
    assert "invalid choice" in error
    assert output == ""
    assert project.list("score:run") == []


def test_review_refuses_to_create_a_step_review(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project, phase_id = _project(tmp_path)
    code, output, error = _invoke(
        tmp_path,
        capsys,
        "review",
        "phase-one",
        "spec",
        "--artifact",
        phase_id,
        "--authority",
        "user-approval",
        "--basis",
        "Approved by the user.",
        "--json",
    )
    assert code == 2
    assert "invalid choice" in error
    assert output == ""
    assert project.list("score:step-review") == []


@pytest.mark.parametrize(
    "change",
    [
        ["--routine-check", "packaging"],
        ["--equivalent-command", "pytest tests/packaging/test_wheel.py::test_install"],
    ],
)
def test_workflow_amend_check_refuses_retired_types(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], change: list[str]
) -> None:
    project, _ = _project(tmp_path)
    code, output, error = _invoke(
        tmp_path,
        capsys,
        "amend-check",
        "build-wheel",
        "--expected-revision",
        "r1",
        "--basis",
        "The wheel install test exercises the same assertion.",
        *change,
    )

    assert code == 2
    assert output == ""
    assert "invalid choice" in error
    assert project.list("score:acceptance") == []
    assert project.list("conductor:assignment-amendment") == []
