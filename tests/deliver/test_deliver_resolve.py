from __future__ import annotations

import json
from pathlib import Path

import pytest
from deliver_run_support import PHASE_CHECKS, FakeRunner, start_run
from deliver_support import PHASE, git, make_world

from orchestra import cli
from orchestra.canon.errors import StaleWriteError
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, MutationResult
from orchestra.conductor.landing.repair_round import end_repair_round
from orchestra.conductor.verification.repair_pass import phase_repair_passes
from orchestra.stage.deliver.preflight import Refused
from orchestra.stage.deliver.resolve import resolve_contradiction
from orchestra.stage.deliver.verify_loop import verify
from tests.deliver.test_deliver_verify_loop import _behaviour, _built


def _contradicted(tmp_path: Path) -> tuple[Project, Path]:
    runner = FakeRunner(
        _behaviour(broken=True, repair=lambda call: "BLOCKED lane-1: R1 forbids the fix")
    )
    project, repo, run = _built(tmp_path, runner)
    assert verify(run) == "repair lane-1: unspecified: R1 forbids the fix"
    return project, repo


def test_resolve_corrects_the_contradicting_repair_pass(tmp_path: Path) -> None:
    project, repo = _contradicted(tmp_path)
    (original,) = phase_repair_passes(project.records(), PHASE)

    resolved = resolve_contradiction(project, repo, PHASE)

    (live,) = phase_repair_passes(project.records(), PHASE)
    assert resolved.rounds == (original.round,)
    assert resolved.record_ids == (live.record["id"],)
    assert live.record["id"] != original.record["id"]
    assert live.outcome == "resolved"
    assert live.round == original.round
    assert "R1 forbids the fix" in live.summary
    assert project.get(original.record["id"])["id"] == original.record["id"]
    assert project.validate() == []


def test_resolve_refuses_when_there_is_no_contradiction(tmp_path: Path) -> None:
    project, repo = make_world(tmp_path, config=PHASE_CHECKS)
    before = project.records()

    with pytest.raises(Refused, match="no active contract contradiction"):
        resolve_contradiction(project, repo, PHASE)

    assert project.records() == before


def test_resolve_refuses_after_the_contradiction_is_already_cleared(tmp_path: Path) -> None:
    project, repo = _contradicted(tmp_path)
    resolve_contradiction(project, repo, PHASE)
    before = [record["id"] for record in project.records()]

    with pytest.raises(Refused, match="no active contract contradiction"):
        resolve_contradiction(project, repo, PHASE)

    assert [record["id"] for record in project.records()] == before


def test_resolve_refuses_when_a_newer_blueprint_already_cleared_it(tmp_path: Path) -> None:
    project, repo = _contradicted(tmp_path)
    planned = project.resolve("score:blueprint", PHASE)
    project.supersede(
        planned["id"],
        record_type="score:blueprint",
        body=(planned.get("body") or "").replace("- base.txt", "- a.txt"),
    )
    before = [record["id"] for record in project.records()]

    with pytest.raises(Refused, match="no active contract contradiction"):
        resolve_contradiction(project, repo, PHASE)

    assert [record["id"] for record in project.records()] == before


def test_verify_runs_again_at_head_after_resolve(tmp_path: Path) -> None:
    project, repo = _contradicted(tmp_path)
    runner = FakeRunner(_behaviour())
    run = start_run(project, repo, runner)
    tree = run.ready.place.worktree
    (tree / "BROKEN").unlink()
    git(tree, "add", "BROKEN")
    git(tree, "commit", "-qm", "clear the blocker")

    assert verify(start_run(project, repo, FakeRunner(_behaviour()))) == (
        "repair lane-1: unspecified: R1 forbids the fix"
    )

    resolve_contradiction(project, repo, PHASE)
    runner = FakeRunner(_behaviour())

    assert verify(start_run(project, repo, runner)) is None
    assert runner.roles() == ["review"]
    (live,) = phase_repair_passes(project.records(), PHASE)
    assert live.outcome == "resolved"


def test_resolve_cli_clears_the_contradiction_and_refuses_when_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project, repo = _contradicted(tmp_path)
    monkeypatch.chdir(repo)

    assert cli.main(["deliver", "resolve", PHASE]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] is True
    assert result["op"] == "deliver-resolve"
    assert result["phase"] == PHASE
    (live,) = phase_repair_passes(project.records(), PHASE)
    assert result["records"] == [live.record["id"]]
    assert result["rounds"] == [live.round]
    assert live.outcome == "resolved"

    assert cli.main(["deliver", "resolve", PHASE]) == 2
    assert "no active contract contradiction" in capsys.readouterr().err


def test_resolve_reports_partial_progress_when_a_later_correction_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo = _contradicted(tmp_path)
    run = start_run(project, repo, FakeRunner(_behaviour()))
    end_repair_round(
        project,
        repo,
        PHASE,
        round_number=2,
        base_revision=git(run.ready.place.worktree, "rev-parse", "HEAD"),
        lanes=["lane-1"],
        failure_fingerprints=["check:clean"],
        outcome="contract-contradiction",
        summary="The second round still contradicts the contract.",
    )
    original = Project.correct
    calls = {"count": 0}

    def flaky(
        self: Project,
        record_id: str,
        *,
        record_type: str | None = None,
        payload: JsonObject | None = None,
        body: str | None = None,
        subject: str | None = None,
        expected_revision: str | None = None,
    ) -> MutationResult:
        calls["count"] += 1
        if calls["count"] == 2:
            raise StaleWriteError("expected revision mismatch")
        return original(
            self,
            record_id,
            record_type=record_type,
            payload=payload,
            body=body,
            subject=subject,
            expected_revision=expected_revision,
        )

    monkeypatch.setattr(Project, "correct", flaky)

    with pytest.raises(RuntimeError, match="resolved 1 of 2 contract contradictions"):
        resolve_contradiction(project, repo, PHASE)

    outcomes = [done.outcome for done in phase_repair_passes(project.records(), PHASE)]
    assert outcomes == ["resolved", "contract-contradiction"]


def test_a_repair_round_can_start_after_resolve(tmp_path: Path) -> None:
    project, repo = _contradicted(tmp_path)
    resolve_contradiction(project, repo, PHASE)
    runner = FakeRunner(_behaviour(broken=True))
    run = start_run(project, repo, runner)

    assert verify(run) is None
    assert "repair" in runner.roles()
    outcomes = [done.outcome for done in phase_repair_passes(project.records(), PHASE)]
    assert outcomes == ["resolved", "repaired"]
