import hashlib
import json
import subprocess
import sys
from pathlib import Path

from record_readers.plant import plant

from orchestra.canon.project import Project, open_store
from orchestra.canon.types import JsonObject, Record

NODE = "test_probe.py::test_probe"


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


def _run(root: Path, *, apply: bool = False, expected: int = 0) -> JsonObject:
    args = [sys.executable, "-m", "orchestra.cli", "store", "recover-evidence", "--cwd", str(root)]
    if apply:
        args.append("--apply")
    result = subprocess.run(args, capture_output=True, text=True)
    assert result.returncode == expected, result.stdout + result.stderr
    return json.loads(result.stdout)


def _seed(store: Path) -> tuple[Project, Record]:
    project = open_store(store)
    project.create(
        record_type="score:effort", subject="quality", payload={"goal": "quality", "kind": "repair"}
    )
    project.create(
        record_type="score:phase",
        subject="gates",
        payload={"effort": "quality", "ordinal": 1, "title": "Gates"},
        body="## Problem\nCheck\n## Approach\nRepair\n## Exit criteria\nProve",
    )
    task = project.create(
        record_type="score:work-item",
        subject="repair",
        payload={
            "effort": "quality",
            "phase": "gates",
            "kind": "repair",
            "title": "Repair",
            "assignee": "",
        },
        body="## Description\nRepair the gate.",
    )
    return project, task


def _red(project: Project, acc: Record) -> tuple[str, str]:
    root = project.project_root
    probe = root / "test_probe.py"
    probe.write_text("def test_probe():\n    assert False\n")
    digest = "sha256:" + hashlib.sha256(probe.read_bytes()).hexdigest()
    (root / ".tuner").mkdir()
    (root / ".tuner" / "manifest.json").write_text(
        json.dumps(
            {
                "claims": [
                    {
                        "id": "probe",
                        "text": "probe",
                        "tests": [NODE],
                        "oracle_hashes": {probe.name: digest},
                    }
                ]
            }
        )
    )
    (root / "orchestra.toml").write_text(
        (Path(__file__).resolve().parents[2] / "orchestra.toml").read_text()
    )
    _git(root, "add", "test_probe.py", ".tuner/manifest.json", "orchestra.toml")
    _git(root, "commit", "-qm", "freeze probe")
    revision = _git(root, "rev-parse", "HEAD")
    project.create(
        record_type="tuner:check-run",
        subject=acc["subject"],
        payload={
            "phase": "p",
            "criterion_id": acc["id"],
            "informed_by": [acc["id"]],
            "method": "tdd",
            "effort": "quality",
            "revision": revision,
            "result": "fail",
            "runner": "orchestra",
            "signed_by": "",
            "failing_node_ids": [NODE],
        },
        body=f"FAILED {NODE} - AssertionError",
    )
    probe.write_text("def test_probe():\n    pass\n")
    return revision, digest


def _suite(project: Project, revision: str, kind: str) -> Record:
    return project.create(
        record_type="tuner:check-run",
        subject="gates-tier2",
        payload={
            "phase": "p",
            "criterion_id": "gates-tier2",
            "method": "check",
            "effort": "quality",
            "revision": revision,
            "result": "fail",
            "evidence_kind": kind,
            "runner": "orchestra",
            "signed_by": "",
        },
        body="suite log",
    )


def test_completed_history_remains_byte_identical(store: Path) -> None:
    project, task = _seed(store)
    project.update(task["id"], transition="in_progress")
    project.update(task["id"], transition="done")
    before = project.records()
    report = _run(store, apply=True)
    assert report["historical"] == []
    assert report["recoverable"] == []
    assert project.list("score:acceptance") == []
    assert project.records() == before


def test_tdd_acceptance_without_a_valid_freeze_requires_fresh_proof(store: Path) -> None:
    project, _task = _seed(store)
    acceptance = plant(
        project,
        "score:acceptance",
        "repair",
        {
            "method": "tdd",
            "effort": "quality",
            "phase": "gates",
            "verify_command": "pytest -q",
        },
    )
    report = _run(store, expected=1)
    assert report["fresh_proof_required"] == [acceptance["id"]]
    assert report["historical"] == []
    assert report["recoverable"] == []


def test_fresh_proof_required_without_attributable_red(store: Path) -> None:
    project, _task = _seed(store)
    before = project.records()
    report = _run(store, apply=True)
    assert report["fresh_proof_required"] == []
    assert report["historical"] == []
    assert project.records() == before


def test_non_suite_evidence_keeps_type_and_subject(store: Path) -> None:
    project, _task = _seed(store)
    report = _run(store, apply=True)
    assert report["historical"] == []
    assert project.list("score:acceptance") == []
    assert project.list("tuner:check-run") == []


def test_migration_replay(store: Path) -> None:
    project, _task = _seed(store)
    before = project.records()
    report = _run(store)
    assert report["recoverable"] == []
    assert project.records() == before
    applied = _run(store, apply=True)
    assert applied["applied"] is False
    assert project.list("score:acceptance") == []
    assert project.records() == before


def test_idempotent_apply_after_recovery(store: Path) -> None:
    project, _task = _seed(store)
    _run(store, apply=True)
    token = project.change_token()
    _run(store, apply=True)
    assert project.change_token() == token
    assert project.list("score:acceptance") == []


def test_explicit_unfrozen_tdd_is_not_oracle_recovery_work(store: Path) -> None:
    project, _task = _seed(store)
    before = project.records()
    report = _run(store, apply=True)
    assert report["fresh_proof_required"] == []
    assert report["recoverable"] == []
    assert project.list("score:acceptance") == []
    assert project.records() == before
