from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from conductor_support import (
    setup_acceptance,
)
from conftest import REPO_ROOT

from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.verification.requirements import release_ready


def _cli(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "orchestra.cli", *args],
        cwd=root,
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT)},
        capture_output=True,
        text=True,
    )


def _task(project: Project) -> Record:
    item = project.create(
        record_type="score:work-item",
        subject="probe",
        payload={
            "title": "Probe",
            "kind": "repair",
            "assignee": "inline",
            "phase": "p1",
            "effort": "alpha",
        },
        body="## Description\n\nProbe.\n\n## Approach\n\nCheck the policy.",
    )
    return project.update(item["id"], transition="in_progress")


def test_task_land_closes_unfrozen_tdd_with_recorded_red(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del monkeypatch
    project, item = setup_acceptance(tmp_path, "tdd", "none")
    phase = project.list("score:phase")[0]
    project.update(
        phase["id"],
        payload={"weight": "light"},
        body="## Problem\n\nP.\n\n## Approach\n\nA.\n\n## Exit criteria\n\nE.\n\n## Requirements\n\nR1: Probe passes.",
    )
    project.update(item["id"], transition="in_progress")
    project.update(item["id"], payload={"requirements": ["R1"], "write_root": str(tmp_path)})
    revision = subprocess.run(
        ["git", "-C", str(tmp_path), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    project.create(
        record_type="tuner:check-run",
        subject="probe",
        payload={
            "criterion_id": "R1",
            "revision": revision,
            "result": "pass",
            "effort": "alpha",
            "phase": "p1",
            "method": "check",
            "signed_by": "",
        },
    )
    evidence: JsonObject = {
        "subject": "probe",
        "kind": "repair",
        "result": "pass",
        "verdict": "pass",
        "evidence": "Run the probe through the production runner.",
    }
    evidence_path = tmp_path.with_suffix(".evidence.json")
    evidence_path.write_text(json.dumps(evidence))
    result = _cli(tmp_path, "task", "land", "probe", "--evidence", str(evidence_path), "--json")
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["state"] == "done"
    assert project.get(item["id"])["lifecycle_state"] == "done"


def test_task_land_closes_a_phase_with_mixed_methods_and_policies(tmp_path: Path) -> None:
    project, item = setup_acceptance(tmp_path, "tdd", "none")
    phase = project.list("score:phase")[0]
    requirements = ["R1", "R2", "R3", "R4"]
    body = "## Problem\n\nMixed proof.\n\n## Approach\n\nCheck each contract.\n\n## Exit criteria\n\nAll pass.\n\n## Requirements\n\n"
    body += "\n".join(f"{rid}: Contract {rid} passes." for rid in requirements)
    project.update(phase["id"], payload={"weight": "light"}, body=body)
    project.update(item["id"], transition="in_progress")
    task_payload: JsonObject = {"requirements": [*requirements], "write_root": str(tmp_path)}
    project.update(item["id"], payload=task_payload)
    revision = subprocess.run(
        ["git", "-C", str(tmp_path), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    for requirement in requirements:
        project.create(
            record_type="tuner:check-run",
            subject=f"probe-{requirement}",
            payload={
                "criterion_id": requirement,
                "revision": revision,
                "result": "pass",
                "effort": "alpha",
                "phase": phase["subject"],
                "method": "check",
                "signed_by": "",
            },
        )
    path = tmp_path.with_suffix(".mixed-evidence.json")
    path.write_text(
        json.dumps(
            {
                "subject": "probe",
                "kind": "repair",
                "result": "pass",
                "verdict": "pass",
                "evidence": "Run all four contracts in one phase.",
            }
        )
    )
    result = _cli(tmp_path, "task", "land", "probe", "--evidence", str(path), "--json")
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["state"] == "done"
    assert project.get(item["id"])["lifecycle_state"] == "done"
    assert release_ready(project.records(), "p1", head=revision)
