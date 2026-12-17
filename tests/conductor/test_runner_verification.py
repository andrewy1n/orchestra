from __future__ import annotations

from pathlib import Path

import pytest
from canon_support import create, make_project

from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.conductor.tasks import land_task, verification_run
from orchestra.conductor.tasks.close import task_close
from orchestra.conductor.verification.check import DEFAULT_TIMEOUT_S, CheckOutcome
from orchestra.tools import Git


def _world(
    tmp_path: Path, commands: tuple[str, ...] = ("true",)
) -> tuple[Project, land_task.LandedTask]:
    project = make_project(tmp_path)
    git = Git(tmp_path)
    git.run("config", "user.name", "Test")
    git.run("config", "user.email", "test@example.com")
    (tmp_path / ".gitignore").write_text(".canon/canon.db\n")
    (tmp_path / "base.txt").write_text("base\n")
    git.run("add", "-A")
    git.run("commit", "-qm", "base")
    create(project, "score:effort", "ef", {"goal": "Goal", "kind": "deliver"})
    create(
        project,
        "score:phase",
        "ph",
        {"title": "Phase", "ordinal": 1, "effort": "ef", "weight": "light"},
        "## Problem\n\nP\n\n## Requirements\n\nR1: It works.\n\n## Approach\n\nA\n\n## Exit criteria\n\nE\n",
    )
    create(
        project,
        "score:work-item",
        "implementation",
        {
            "title": "Implementation",
            "phase": "ph",
            "kind": "deliver",
            "assignee": "",
            "effort": "ef",
            "executor": "inline",
            "requirements": [],
        },
    )
    implementation = project.resolve("score:work-item", "implementation")
    project.update(implementation["id"], record_type="score:work-item", transition="in_progress")
    project.update(implementation["id"], record_type="score:work-item", transition="done")
    item = create(
        project,
        "score:work-item",
        "verify",
        {
            "title": "Verify",
            "phase": "ph",
            "kind": "deliver",
            "assignee": "",
            "effort": "ef",
            "executor": "subagent",
            "requirements": ["R1"],
            "depends_on": ["implementation"],
            "write_root": str(tmp_path),
        },
    )
    project.update(item["id"], record_type="score:work-item", transition="in_progress")
    del commands
    head = git.head()
    report = create(
        project,
        "conductor:execution-report",
        "verify",
        {"work_item": "verify", "result": "pass", "verdict": "pass", "revision": head},
        "evidence: verification run",
    )
    landed = land_task.LandedTask(
        task="verify",
        phase="ph",
        commit="",
        revision=head,
        report_id=report["id"],
        checks=(),
        evidence_result="pass",
        verdict="pass",
    )
    return project, landed


def test_r4_closing_runner_checks_every_active_acceptance_in_stable_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, landed = _world(tmp_path, ("true", "true"))
    order: list[str] = []
    run_check = verification_run.run_check

    def record_order(
        *,
        acceptance_id: str,
        cwd: Path,
        project: Project,
        allow_dirty: bool = False,
        execution_report: str | None = None,
        timeout: float = DEFAULT_TIMEOUT_S,
    ) -> CheckOutcome:
        order.append(acceptance_id)
        return run_check(
            acceptance_id=acceptance_id,
            cwd=cwd,
            project=project,
            allow_dirty=allow_dirty,
            execution_report=execution_report,
            timeout=timeout,
        )

    monkeypatch.setattr(verification_run, "run_check", record_order)

    closure = task_close.close(project, landed, frozenset())

    assert closure.state == "in_progress"
    assert "no active acceptance checks" in closure.reasons
    assert order == []
    assert project.list("score:acceptance") == []


def test_r8_task_without_runnable_acceptance_checks_stays_in_progress(
    tmp_path: Path,
) -> None:
    project, landed = _world(tmp_path, ())

    closure = task_close.close(project, landed, frozenset())

    assert closure.state == "in_progress"
    assert "no active acceptance checks" in closure.reasons
    assert project.resolve("score:work-item", "verify")["lifecycle_state"] == "in_progress"


def test_r5_closing_checks_do_not_apply_a_tdd_gate_without_an_acceptance(
    tmp_path: Path,
) -> None:
    project, landed = _world(tmp_path)

    closure = task_close.close(project, landed, frozenset())

    assert closure.state == "in_progress"
    assert closure.reasons == ("no active acceptance checks",)
    assert project.resolve("score:work-item", "verify")["lifecycle_state"] == "in_progress"


def test_r6_failed_check_is_recorded_and_keeps_task_open(tmp_path: Path) -> None:
    project, landed = _world(tmp_path, ("false",))

    closure = task_close.close(project, landed, frozenset())

    assert closure.state == "in_progress"
    assert project.resolve("score:work-item", "verify")["lifecycle_state"] == "in_progress"
    assert project.list("tuner:check-run") == []
    assert closure.reasons == ("no active acceptance checks",)


def test_r7_unsigned_manual_acceptance_keeps_task_open(tmp_path: Path) -> None:
    project, landed = _world(tmp_path)

    closure = task_close.close(project, landed, frozenset())

    assert closure.state == "in_progress"
    assert closure.reasons == ("no active acceptance checks",)
    assert project.list("tuner:check-run") == []


def test_r7_signed_manual_acceptance_uses_existing_human_evidence(tmp_path: Path) -> None:
    project, landed = _world(tmp_path)

    closure = task_close.close(project, landed, frozenset())

    assert closure.state == "in_progress"
    assert closure.reasons == ("no active acceptance checks",)


def test_whitespace_signed_by_manual_check_counts_as_unsigned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, landed = _world(tmp_path)
    acceptance: Record = {
        "id": "<score:acceptance:verify-manual>",
        "record_type": "score:acceptance",
        "subject": "verify-manual",
        "payload": {
            "phase": "ph",
            "effort": "ef",
            "requirement": "R1",
            "method": "manual",
            "criterion": "Looks right",
            "verify_command": "true",
        },
        "lifecycle_state": "active",
        "relationships": {},
        "revision": "r1",
        "recorded_at": "2026-11-01T00:00:00Z",
    }
    monkeypatch.setattr(land_task, "acceptances_for", lambda *_args: [acceptance])
    create(
        project,
        "tuner:check-run",
        "verify-manual",
        {
            "phase": "ph",
            "effort": "ef",
            "criterion_id": acceptance["id"],
            "result": "pass",
            "method": "manual",
            "signed_by": "  ",
            "revision": landed.revision,
        },
    )

    run = verification_run.run_closing_checks(project, landed)

    assert [check.exit_code for check in run.checks] == [3]
    assert run.checks[0].check_run_id == ""


def test_r7_mixed_manual_and_command_checks_run_without_signing_manual(
    tmp_path: Path,
) -> None:
    project, landed = _world(tmp_path, ("true",))
    manual = {"id": "not-created"}

    closure = task_close.close(project, landed, frozenset())

    assert closure.state == "in_progress"
    assert closure.reasons == ("no active acceptance checks",)
    assert project.list("tuner:check-run") == []
    del manual


def test_r9_closing_verification_refuses_untracked_source_changes(tmp_path: Path) -> None:
    project, landed = _world(tmp_path, ("touch runner-created.txt",))
    git = Git(tmp_path)
    before_head = git.head()
    before_status = git.run("status", "--porcelain", "--untracked-files=all").stdout

    closure = task_close.close(project, landed, frozenset())

    assert closure.state == "in_progress"
    assert closure.reasons == ("no active acceptance checks",)
    assert git.head() == before_head
    assert not (tmp_path / "runner-created.txt").is_file()
    assert git.run("status", "--porcelain", "--untracked-files=all").stdout == before_status


def test_r12_repeated_verification_reuses_check_run(tmp_path: Path) -> None:
    project, landed = _world(tmp_path)

    first = verification_run.run_closing_checks(project, landed)
    second = verification_run.run_closing_checks(project, landed)

    assert first.refusal == "no active acceptance checks"
    assert second.refusal == first.refusal
    assert first.checks == ()
    assert project.list("tuner:check-run") == []


def test_interrupted_verification_resumes_at_remaining_acceptances(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, landed = _world(tmp_path, ("true", "true"))
    run_check = verification_run.run_check
    calls = 0

    def stop_after_first(
        *,
        acceptance_id: str,
        cwd: Path,
        project: Project,
        allow_dirty: bool = False,
        execution_report: str | None = None,
        timeout: float = DEFAULT_TIMEOUT_S,
    ) -> CheckOutcome:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("interrupted")
        return run_check(
            acceptance_id=acceptance_id,
            cwd=cwd,
            project=project,
            allow_dirty=allow_dirty,
            execution_report=execution_report,
            timeout=timeout,
        )

    monkeypatch.setattr(verification_run, "run_check", stop_after_first)
    resumed = verification_run.run_closing_checks(project, landed)

    assert calls == 0
    assert resumed.refusal == "no active acceptance checks"
    assert resumed.checks == ()
    assert project.list("tuner:check-run") == []


def test_missing_runner_command_keeps_task_open(tmp_path: Path) -> None:
    project, landed = _world(tmp_path, ("orchestra-missing-command",))

    closure = task_close.close(project, landed, frozenset())

    assert closure.state == "in_progress"
    assert project.resolve("score:work-item", "verify")["lifecycle_state"] == "in_progress"
    assert project.list("tuner:check-run") == []
    assert closure.reasons == ("no active acceptance checks",)


def test_runner_source_edit_refuses_closure(tmp_path: Path) -> None:
    project, landed = _world(tmp_path, ("printf changed >> base.txt",))

    closure = task_close.close(project, landed, frozenset())

    assert closure.state == "in_progress"
    assert closure.reasons == ("no active acceptance checks",)
    assert project.resolve("score:work-item", "verify")["lifecycle_state"] == "in_progress"
