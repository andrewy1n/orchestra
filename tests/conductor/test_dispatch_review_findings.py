from __future__ import annotations

import json
from pathlib import Path

import pytest
from canon_support import create, make_project
from test_task_land import EVIDENCE, PHASE, _evidence_file, _git, _land_cli, _world
from test_wave_end import _world as _end_world

from orchestra.canon.project import open_store
from orchestra.conductor.landing.landing import LandingPlaceError
from orchestra.conductor.tasks import land_task, wave
from orchestra.conductor.verification.check import run_check
from orchestra.tools.git import Git

NO_LANDING_BODY = "## Problem\n\np\n\n## Approach\n\na\n\n## Exit criteria\n\ne\n"


def test_a_verified_requirement_closes_without_an_acceptance(tmp_path: Path) -> None:
    project, repo, _ = _world(tmp_path)
    result = _land_cli(repo, _evidence_file(tmp_path))
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["state"] == "done"
    assert project.list("score:acceptance") == []
    assert project.resolve("score:work-item", "a")["lifecycle_state"] == "done"


def test_run_check_refuses_a_missing_acceptance(tmp_path: Path) -> None:
    _project, repo, tree = _world(tmp_path)
    result = run_check(acceptance_id="missing", cwd=tree, project=open_store(repo))
    assert result.exit_code == 4
    assert open_store(repo).list("score:acceptance") == []


def test_needs_human_evidence_does_not_open_a_continuity_question(tmp_path: Path) -> None:
    project, repo, _ = _world(tmp_path)
    evidence = _evidence_file(tmp_path, verdict="inconclusive", needs_human=True)
    result = _land_cli(repo, evidence)
    assert result.returncode != 0
    assert "needs_human" in f"{result.stdout}{result.stderr}"
    assert project.list("score:continuity-question") == []
    assert project.resolve("score:work-item", "a")["lifecycle_state"] == "in_progress"


def test_a_non_pass_verdict_does_not_close_the_task(tmp_path: Path) -> None:
    project, repo, _ = _world(tmp_path)
    result = _land_cli(repo, _evidence_file(tmp_path, verdict="delta"))
    assert result.returncode == 1
    assert project.resolve("score:work-item", "a")["lifecycle_state"] == "in_progress"


def test_land_does_not_call_the_check_runner_without_an_acceptance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo, _ = _world(tmp_path)
    calls: list[str] = []

    def spy(**_kwargs: object) -> None:
        calls.append("run")

    monkeypatch.setattr(land_task, "run_check", spy)
    landed = land_task.land(project, repo, "a", _evidence_file(tmp_path))
    assert calls == []
    assert landed.checks == ()


def test_staged_canon_changes_refuse_the_task_commit(tmp_path: Path) -> None:
    project, repo, tree = _world(tmp_path)
    (tree / ".canon").mkdir(exist_ok=True)
    (tree / ".canon" / "extra.json").write_text("{}\n")
    (tree / "work.txt").write_text("work\n")
    _git(tree, "add", "-f", ".canon/extra.json")
    with pytest.raises(land_task.LandError, match=r"staged \.canon"):
        land_task.land(project, repo, "a", _evidence_file(tmp_path))
    assert _git(tree, "log", "--format=%s", "-1") == "base"


def test_unstaged_canon_changes_stay_out_of_the_task_commit(tmp_path: Path) -> None:
    project, repo, tree = _world(tmp_path)
    (tree / ".canon").mkdir(exist_ok=True)
    (tree / ".canon" / "extra.json").write_text("{}\n")
    (tree / "work.txt").write_text("work\n")
    land_task.land(project, repo, "a", _evidence_file(tmp_path))
    files = _git(tree, "show", "--name-only", "--format=", "HEAD").splitlines()
    assert files == ["work.txt"]


def test_versioned_canon_metadata_goes_into_the_task_commit(tmp_path: Path) -> None:
    project, repo, tree = _world(tmp_path)
    (tree / ".canon" / "schemas").mkdir(parents=True)
    (tree / ".canon" / "schemas" / "new.json").write_text("{}\n")
    (tree / ".canon" / "config.json").write_text("{}\n")
    (tree / ".canon" / "extra.json").write_text("{}\n")
    _git(tree, "add", ".canon/config.json")
    land_task.land(project, repo, "a", _evidence_file(tmp_path))
    files = _git(tree, "show", "--name-only", "--format=", "HEAD").splitlines()
    assert files == [".canon/config.json", ".canon/schemas/new.json"]


def test_an_edited_and_a_deleted_schema_snapshot_go_into_the_task_commit(tmp_path: Path) -> None:
    project, repo, tree = _world(tmp_path)
    schemas = tree / ".canon" / "schemas"
    schemas.mkdir(parents=True)
    (schemas / "edited.json").write_text("{}\n")
    (schemas / "removed.json").write_text("{}\n")
    _git(tree, "add", ".canon/schemas")
    _git(tree, "commit", "-qm", "snapshots")
    (schemas / "edited.json").write_text('{"version": 2}\n')
    (schemas / "removed.json").unlink()
    land_task.land(project, repo, "a", _evidence_file(tmp_path))
    changes = _git(tree, "show", "--name-status", "--format=", "HEAD").splitlines()
    assert changes == ["M\t.canon/schemas/edited.json", "D\t.canon/schemas/removed.json"]


def test_evidence_for_another_revision_is_refused(tmp_path: Path) -> None:
    project, repo, tree = _world(tmp_path)
    (tree / "work.txt").write_text("work\n")
    with pytest.raises(land_task.LandError, match="evidence revision"):
        land_task.land(project, repo, "a", _evidence_file(tmp_path, revision="0" * 40))
    assert _git(tree, "log", "--format=%s", "-1") == "base"


def test_evidence_for_the_current_head_lands(tmp_path: Path) -> None:
    project, repo, tree = _world(tmp_path)
    head = _git(tree, "rev-parse", "HEAD")
    landed = land_task.land(project, repo, "a", _evidence_file(tmp_path, revision=head))
    assert landed.task == EVIDENCE["subject"]


def test_wave_requires_landing_even_from_a_linked_worktree(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / "base.txt").write_text("base\n")
    _git(tmp_path, "add", "base.txt")
    _git(tmp_path, "commit", "-qm", "base")
    _git(tmp_path, "branch", "-M", "main")
    create(project, "score:effort", "ef", {"goal": "g", "kind": "deliver"})
    create(
        project,
        "score:phase",
        "ph",
        {"title": "Ph", "ordinal": 1, "effort": "ef"},
        NO_LANDING_BODY,
    )
    create(
        project,
        "score:work-item",
        "a",
        {
            "title": "a",
            "phase": "ph",
            "kind": "deliver",
            "assignee": "",
            "effort": "ef",
            "executor": "inline",
        },
        "## Description\n\nd\n\n## Approach\n\na",
    )
    linked = tmp_path / ".worktrees" / "feature"
    _git(tmp_path, "worktree", "add", "-q", "-b", "feature", str(linked))
    assert Git(linked).root() == linked
    assert Git(linked).primary_checkout() == tmp_path
    with pytest.raises(LandingPlaceError, match="phase 'ph' has no ## Landing section"):
        wave.start(project, Git(linked).primary_checkout(), "ph")


def test_wave_end_skips_a_task_that_is_not_closed(tmp_path: Path) -> None:
    project, repo = _end_world(tmp_path, {"a": "true"})
    (repo / ".worktrees" / f"{PHASE}--a" / "a.txt").write_text("a\n")
    evidence = repo / "a.json"
    evidence.write_text(json.dumps({**EVIDENCE, "evidence": "e"}))
    land_task.land(project, repo, "a", evidence)
    result = wave.end(project, repo, PHASE)
    assert result.merged == ()
    assert result.skipped == (("a", "task is not closed"),)


def test_a_retried_land_at_the_same_revision_reuses_the_execution_report(tmp_path: Path) -> None:
    project, repo, _ = _world(tmp_path)
    evidence = _evidence_file(tmp_path)
    land_task.land(project, repo, "a", evidence)
    land_task.land(project, repo, "a", evidence)
    reports = [r for r in project.list("conductor:execution-report") if r["subject"] == "a"]
    assert len(reports) == 1
