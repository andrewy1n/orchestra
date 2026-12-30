from __future__ import annotations

import io
from pathlib import Path

import pytest

from orchestra.canon.check_run import read_check_run
from orchestra.canon.project import Project, open_store
from orchestra.canon.types import JsonObject, Record
from orchestra.canon.validation import ValidationError
from orchestra.cli import main
from orchestra.conductor.landing.repair_round import collect_store_failures
from orchestra.conductor.verification.repair_records import open_repair, sign_off
from orchestra.config.project_config import load_project_config
from orchestra.score.planning.repair import REPAIR_TYPE, read_repair
from orchestra.tools import Git

PHASE_BODY = "## Problem\n\nWrong result.\n\n## Approach\n\nCorrect it.\n\n## Exit criteria\n\nCorrect result."


@pytest.fixture
def project(store: Path) -> Project:
    project = open_store(store)
    project.create(record_type="score:effort", subject="workflow", payload={"goal": "Work"})
    return project


def _repair(project: Project, **extra: str) -> Record:
    return open_repair(
        project,
        "wrong-result",
        title="Wrong result",
        source="manual",
        observed="It returns zero.",
        expected="It returns one.",
        fields={"effort": "workflow", **extra},
    )


def _phase(project: Project, slug: str, repairs: list[str]) -> Record:
    return project.create(
        record_type="score:phase",
        subject=slug,
        payload={"title": slug, "ordinal": 1, "effort": "workflow", "repairs": [*repairs]},
        body=PHASE_BODY,
    )


@pytest.mark.parametrize(
    ("fields", "body", "error"),
    [
        ({}, None, "effort or area"),
        ({"effort": "workflow", "area": "general"}, None, "effort or area"),
        ({"effort": "workflow", "source": " "}, None, "source"),
        ({"effort": "workflow", "title": ""}, None, "title"),
        ({"effort": "workflow"}, "## Observed\n\nZero", "Expected"),
        ({"effort": "workflow"}, "## Expected\n\nOne", "Observed"),
        (
            {"effort": "workflow", "regression_test": "tests/test_repair.py"},
            None,
            "regression_test",
        ),
        ({"effort": "workflow", "exception": "Reason"}, None, "exception_approved_by"),
        (
            {"effort": "workflow", "resolution": "duplicate", "resolution_reason": "Same"},
            None,
            "duplicate_of",
        ),
    ],
)
def test_repair_validation(
    project: Project, fields: JsonObject, body: str | None, error: str
) -> None:
    with pytest.raises(ValidationError, match=error):
        project.create(
            record_type=REPAIR_TYPE,
            subject="wrong-result",
            payload={"title": "Wrong result", "source": "manual", **fields},
            body=body or "## Observed\n\nZero\n\n## Expected\n\nOne",
        )


def test_repro_rejects_a_passing_check_run(project: Project) -> None:
    passing = project.create(
        record_type="tuner:check-run",
        subject="passing",
        payload={
            "effort": "workflow",
            "criterion_id": "passing",
            "revision": "head",
            "method": "check",
            "signed_by": "",
            "result": "pass",
        },
    )
    with pytest.raises(ValidationError, match="repro must name a failed check-run"):
        _repair(project, repro=passing["id"])


def test_phase_links_allow_superseding_and_withdrawing(project: Project) -> None:
    repair = _repair(project)
    with pytest.raises(ValidationError, match="missing"):
        _phase(project, "unknown", ["missing"])
    with pytest.raises(ValidationError, match="repeats"):
        _phase(project, "duplicates", ["wrong-result", "wrong-result"])
    original = _phase(project, "first", ["wrong-result"])
    revised = project.supersede(original["id"], body=PHASE_BODY.replace("Correct it.", "Fix it."))[
        "record"
    ]
    with pytest.raises(ValidationError, match="already links"):
        _phase(project, "second", ["wrong-result"])
    with pytest.raises(ValidationError, match="planned phase"):
        project.update(repair["id"], payload={"resolution": "fixed"})
    project.update(revised["id"], transition="withdrawn")
    project.update(repair["id"], payload={"resolution": "fixed"})
    with pytest.raises(ValidationError, match="closed"):
        _phase(project, "second", ["wrong-result"])
    assert project.validate() == []


def _command(project: Project, verb: str, *args: str) -> int:
    return main(
        [
            "repair",
            verb,
            *args,
            "--cwd",
            str(project.project_root),
            "--store",
            str(project.store_path),
        ]
    )


def test_reproduce_records_a_failed_run_for_an_area_repair_without_an_effort(
    project: Project,
) -> None:
    root = project.project_root
    git = Git(root)
    (root / ".gitignore").write_text(".canon/\n")
    git.text("add", ".gitignore")
    git.text("commit", "-qm", "Ignore test store")
    project.create(
        record_type="composer:area",
        subject="general",
        payload={"title": "General"},
        body="## Scope\n\nEverything.",
    )
    open_repair(
        project,
        "area-fault",
        title="Area fault",
        source="check:unit",
        observed="Zero.",
        expected="One.",
        fields={"area": "general"},
    )

    assert _command(project, "reproduce", "area-fault", "--command", "false") == 1

    record = project.find(REPAIR_TYPE, "area-fault")
    assert record is not None
    repro = read_repair(record).repro
    assert repro is not None
    run = read_check_run(project.get(repro))
    assert (run.repair, run.result, run.effort) == ("area-fault", "fail", "")
    assert project.validate() == []


def test_reproduce_and_resolve(project: Project) -> None:
    root = project.project_root
    git = Git(root)
    (root / ".gitignore").write_text(".canon/\n")
    git.text("add", ".gitignore")
    git.text("commit", "-qm", "Ignore test store")
    assert (
        _command(
            project,
            "open",
            "Wrong result",
            "--effort",
            "workflow",
            "--observed",
            "It returns zero.",
            "--expected",
            "It returns one.",
        )
        == 0
    )
    assert _command(project, "reproduce", "wrong-result", "--command", "true") == 0
    repair = project.find(REPAIR_TYPE, "wrong-result")
    assert repair is not None
    assert read_repair(repair).repro is None
    assert _command(project, "reproduce", "wrong-result", "--command", "false") == 1
    repair = project.find(REPAIR_TYPE, "wrong-result")
    assert repair is not None
    repro = read_repair(repair).repro
    assert repro is not None
    run = read_check_run(project.get(repro))
    assert (run.revision, run.repair, run.phase, run.result) == (
        git.head(),
        "wrong-result",
        None,
        "fail",
    )
    assert run.record["subject"] == "repair:wrong-result"
    assert len(project.list("tuner:check-run")) == 2
    with pytest.raises(SystemExit):
        _command(project, "resolve", "wrong-result", "--resolution", "fixed", "--reason", "Fixed")
    assert (
        _command(
            project,
            "resolve",
            "wrong-result",
            "--resolution",
            "cannot-reproduce",
            "--reason",
            "Intermittent",
        )
        == 0
    )
    assert project.validate() == []


class _Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_human_commands_require_confirmation(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    repair = _repair(project, proof="visual")
    args = ("wrong-result", "--reason", "Visual inspection")
    token = project.change_token()
    monkeypatch.setattr("sys.stdin", io.StringIO("wrong-result\n"))
    assert _command(project, "approve-exception", *args) != 0
    assert _command(project, "sign-off", "wrong-result", "--phase", "fix") != 0
    monkeypatch.setattr("sys.stdin", _Terminal("wrong-result\n"))
    monkeypatch.setattr("sys.stdout", _Terminal())
    monkeypatch.setenv("ORCHESTRA_JOB", "1")
    assert _command(project, "approve-exception", *args) != 0
    assert _command(project, "sign-off", "wrong-result", "--phase", "fix") != 0
    assert project.change_token() == token
    monkeypatch.delenv("ORCHESTRA_JOB")
    assert _command(project, "approve-exception", *args) == 0
    saved = read_repair(project.get(repair["id"]))
    assert saved.exception == "Visual inspection"
    assert saved.exception_approved_by == "test"
    _phase(project, "fix", ["wrong-result"])
    run = read_check_run(
        sign_off(project, "wrong-result", phase="fix", revision="rev", signed_by="test")
    )
    assert (run.method, run.result, run.signed_by, run.check) == ("manual", "pass", "test", None)
    assert (run.trigger, run.phase, run.repair) == ("phase-verify", "fix", "wrong-result")
    assert run.record["subject"] == "fix:repair-wrong-result"


def test_repair_runs_are_scoped_by_phase_field(project: Project, tmp_path: Path) -> None:
    repair = _repair(project)
    root = tmp_path / "configuration"
    root.mkdir()
    (root / "orchestra.toml").write_text(
        '[verify.unit]\nrunner = ["true", "{tests}", "{report}"]\n'
    )
    config = load_project_config(root)
    repro = project.create(
        record_type="tuner:check-run",
        subject="repair:wrong-result",
        payload={
            "repair": repair["subject"],
            "criterion_id": "repair:wrong-result",
            "effort": "workflow",
            "revision": "head",
            "method": "check",
            "signed_by": "",
            "result": "fail",
        },
    )
    proof = project.create(
        record_type="tuner:check-run",
        subject="repair:repair-wrong-result",
        payload={
            "repair": repair["subject"],
            "criterion_id": "repair:repair-wrong-result",
            "effort": "workflow",
            "phase": "repair",
            "trigger": "phase-verify",
            "revision": "head",
            "method": "check",
            "signed_by": "",
            "result": "fail",
        },
    )
    assert collect_store_failures([repro], "repair", config=config) == ()
    assert collect_store_failures([repro, proof], "wrong-result", config=config) == ()
    (failure,) = collect_store_failures([repro, proof], "repair", config=config)
    assert failure.fingerprint == "check:repair:repair-wrong-result"
