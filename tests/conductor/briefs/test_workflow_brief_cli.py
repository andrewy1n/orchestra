from __future__ import annotations

import json
from pathlib import Path

import pytest
from canon_support import make_project

from orchestra.canon.types import JsonValue
from orchestra.cli import main
from orchestra.conductor.briefs import render

EFFORT = "brief-cli-effort"
READY_PHASE = "ready-phase"
BLOCKED_PHASE = "blocked-phase"
STEP = "spec"
BRIEF_TEXT = "Write the specification for {phase}."
PHASE_BODY = (
    "## Problem\nMeet the contract.\n"
    "## Requirements\nR1: Preserve the workflow contract.\n"
    "## Approach\nUse the reviewed design.\n"
    "## Exit criteria\nVerify the result.\n"
)


@pytest.fixture(autouse=True)
def _test_sections(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(render, "STEP_TABLE", {STEP: (render.Section("test-section"),)})
    monkeypatch.setattr(render, "_read", lambda name, source: BRIEF_TEXT)


def _invoke(root: Path, capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str, str]:
    try:
        code = main(["workflow", *args, "--store", str(root)])
    except SystemExit as exit_:
        code = exit_.code if isinstance(exit_.code, int) else 1
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _seed_run(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project = make_project(root)
    (root / "orchestra.toml").write_text(
        '[verify.unit]\nrunner = ["python", "{tests}", "--junitxml={report}"]\n',
        encoding="utf-8",
    )
    project.create(
        record_type="score:effort",
        subject=EFFORT,
        payload={"goal": "Brief CLI", "kind": "deliver"},
    )
    for ordinal, (slug, depends_on) in enumerate(
        ((READY_PHASE, []), (BLOCKED_PHASE, [READY_PHASE])), start=1
    ):
        dependencies: list[JsonValue] = list(depends_on)
        project.create(
            record_type="score:phase",
            subject=slug,
            payload={
                "title": slug,
                "ordinal": ordinal,
                "effort": EFFORT,
                "weight": "light",
                "depends_on": dependencies,
            },
            body=PHASE_BODY,
        )
    selector = f"{READY_PHASE},{BLOCKED_PHASE}"
    _, output, _ = _invoke(root, capsys, "preview", EFFORT, selector, "phase", "--json")
    token = json.loads(output)["snapshot_token"]
    code, output, error = _invoke(
        root, capsys, "start", EFFORT, selector, "phase", "--snapshot-token", token, "--json"
    )
    assert code != 0, output
    assert "invalid choice" in output + error
    assert project.list("score:run") == []


def test_start_writes_no_run_and_brief_prints_for_a_light_phase(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _seed_run(tmp_path, capsys)

    code, output, error = _invoke(tmp_path, capsys, "brief", READY_PHASE, STEP)

    assert code == 0, output + error
    assert READY_PHASE in output
    code, output, error = _invoke(tmp_path, capsys, "brief", BLOCKED_PHASE, STEP)
    assert code != 0
    assert "not done" in output + error


def test_malformed_config_is_reported(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _seed_run(tmp_path, capsys)
    (tmp_path / "orchestra.toml").write_text("[invalid\n", encoding="utf-8")

    code, output, error = _invoke(tmp_path, capsys, "brief", READY_PHASE, STEP)

    assert code != 0
    assert output == ""
    assert "invalid TOML" in error
