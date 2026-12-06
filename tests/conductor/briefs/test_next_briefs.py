from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

import pytest
from conductor_support import EFFORT, HEAD, PHASE, Cli, Phase, green_worktree, seed

from orchestra.canon.project import open_store
from orchestra.cli import main

STEPS = ("spec", "design", "tasks", "execute", "verify", "land")
ReviewedStep = Literal["spec", "design", "tasks"]
UPSTREAM_REVIEWS: dict[str, tuple[ReviewedStep, ...]] = {
    "spec": (),
    "design": ("spec",),
    "tasks": ("spec", "design"),
    "execute": ("spec", "design", "tasks"),
    "verify": ("spec", "design", "tasks"),
    "land": ("spec", "design", "tasks"),
}


def _review(phase: Phase, step: ReviewedStep) -> None:
    del phase, step


def _execution_reports(phase: Phase) -> None:
    for subject in (f"{PHASE}-impl", f"verify-{PHASE}"):
        phase.create(
            "conductor:execution-report",
            subject,
            {
                "work_item": subject,
                "result": "pass",
                "verdict": "pass",
                "revision": HEAD,
                "effort": EFFORT,
            },
        )


def _proof(phase: Phase, revision: str) -> None:
    phase.create(
        "conductor:proof-packet",
        PHASE,
        {"phase": PHASE, "effort": EFFORT, "revision": revision, "base": "main", "kind": "claims"},
        "## Look\nl\n\n## Machine\nm\n\n## Attention\nnone\n\n## Diff\nno tree change\n",
    )


def _specify(phase: Phase) -> None:
    project = open_store(phase.store)
    record = project.resolve("score:phase", PHASE)
    body = record.get("body") or ""
    project.update(
        record["id"],
        record_type="score:phase",
        payload={"weight": "light"},
        body=body.replace(
            "## Approach", "## Requirements\n\nR1: Preserve the contract.\n\n## Approach"
        ),
    )
    item = project.resolve("score:work-item", f"{PHASE}-impl")
    project.update(item["id"], record_type="score:work-item", payload={"requirements": ["R1"]})


def _make_ready(phase: Phase, step: str) -> None:
    _specify(phase)
    for upstream in UPSTREAM_REVIEWS[step]:
        _review(phase, upstream)
    if step in ("verify", "land"):
        _execution_reports(phase)
    if step == "land":
        revision = green_worktree(phase)
        phase.check_run(criterion="R1", revision=revision)
        _proof(phase, revision)


def _invoke(store: Path, capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str, str]:
    try:
        code = main(["workflow", *args, "--store", str(store)])
    except SystemExit as exit_:
        code = exit_.code if isinstance(exit_.code, int) else 1
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _start(store: Path, capsys: pytest.CaptureFixture[str], step: str) -> None:
    _, output, _ = _invoke(store, capsys, "preview", EFFORT, PHASE, step, "--json")
    token = json.loads(output)["snapshot_token"]
    code, output, error = _invoke(
        store, capsys, "start", EFFORT, PHASE, step, "--snapshot-token", token, "--json"
    )
    assert code != 0, output
    assert "invalid choice" in output + error


@pytest.mark.parametrize("step", STEPS)
def test_every_ready_step_has_brief(
    store: Path, cli: Cli, capsys: pytest.CaptureFixture[str], step: str
) -> None:
    phase = seed(store, cli)
    _make_ready(phase, step)
    _start(store, capsys, step)
    assert open_store(phase.store).list("score:run") == []

    code, output, error = _invoke(store, capsys, "brief", PHASE, step)
    assert code == 0, output + error
    assert output.strip()
    assert PHASE in output


def test_blocked_step_has_no_brief_through_next(
    store: Path, cli: Cli, capsys: pytest.CaptureFixture[str]
) -> None:
    phase = seed(store, cli)
    _make_ready(phase, "design")
    _start(store, capsys, "tasks")
    assert open_store(phase.store).list("score:run") == []
    code, output, error = _invoke(store, capsys, "brief", PHASE, "tasks")
    assert code == 0, output + error
    assert PHASE in output
