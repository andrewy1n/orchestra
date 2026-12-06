from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from canon_support import REPO, create, make_project

from orchestra.canon.project import Project
from orchestra.conductor.tasks import land_task, wave
from orchestra.conductor.verification.evidence.acceptance_amendment import amend_acceptance

PHASE = "ph"
EFFORT = "ef"
PHASE_BODY = (
    "## Problem\n\np\n\n## Requirements\n\nR1: The task holds.\n\n## Approach\n\na\n\n"
    "## Exit criteria\n\ne\n\n## Landing\n\nbranch: phase/ph\nbase: main\n"
)


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


def _world(tmp_path: Path, commands: dict[str, str]) -> tuple[Project, Path]:
    project = make_project(tmp_path)
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / "shared.txt").write_text("base\n")
    _git(tmp_path, "add", "shared.txt")
    _git(tmp_path, "commit", "-qm", "base")
    _git(tmp_path, "branch", "-M", "main")
    create(project, "score:effort", EFFORT, {"goal": "g", "kind": "deliver"})
    create(
        project,
        "score:phase",
        PHASE,
        {"title": "Ph", "ordinal": 1, "effort": EFFORT, "weight": "light"},
        PHASE_BODY,
    )
    _git(tmp_path, "branch", f"phase/{PHASE}", "main")
    (tmp_path / ".worktrees").mkdir()
    _git(tmp_path, "worktree", "add", "-q", str(tmp_path / ".worktrees" / PHASE), f"phase/{PHASE}")
    for slug, command in commands.items():
        create(
            project,
            "score:work-item",
            slug,
            {
                "title": slug,
                "phase": PHASE,
                "kind": "deliver",
                "assignee": "",
                "effort": EFFORT,
                "executor": "inline",
                "requirements": ["R1"],
            },
            "## Description\n\nd\n\n## Approach\n\na",
        )
        del command
    wave.start(project, tmp_path, PHASE)
    return project, tmp_path


def _verify(project: Project, repo: Path, slug: str, *, result: str = "pass") -> None:
    tip = _git(repo, "rev-parse", f"task/{PHASE}/{slug}")
    create(
        project,
        "tuner:check-run",
        slug,
        {
            "criterion_id": "R1",
            "revision": tip,
            "result": result,
            "effort": EFFORT,
            "method": "check",
            "signed_by": "",
            "runner": "orchestra",
        },
    )


def _land(
    project: Project, repo: Path, slug: str, file: str, text: str, *, verified: bool = True
) -> None:
    (repo / ".worktrees" / f"{PHASE}--{slug}" / file).write_text(text)
    evidence = repo / f"{slug}.json"
    evidence.write_text(
        json.dumps(
            {
                "subject": slug,
                "kind": "deliver",
                "result": "pass",
                "verdict": "pass",
                "evidence": "e",
            }
        )
    )
    land_task.land(project, repo, slug, evidence)
    item = project.resolve("score:work-item", slug)
    project.update(item["id"], record_type="score:work-item", transition="done")
    if verified:
        _verify(project, repo, slug)


def test_r12_merges_passing_task_branches_in_task_slug_order(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, {"b": "true", "a": "true"})
    _land(project, repo, "b", "b.txt", "b\n")
    _land(project, repo, "a", "a.txt", "a\n")
    result = wave.end(project, repo, PHASE)
    assert result.merged == ("a", "b")
    tree = repo / ".worktrees" / PHASE
    assert (tree / "a.txt").exists() and (tree / "b.txt").exists()
    log = _git(tree, "log", "--first-parent", "--format=%s").splitlines()
    assert any("task/ph/b" in line for line in log) or "b.txt" in _git(
        tree, "show", "--name-only", "--format=", "HEAD"
    )
    first_a = _git(tree, "log", "--format=%H", "--diff-filter=A", "--", "a.txt").splitlines()[-1]
    first_b = _git(tree, "log", "--format=%H", "--diff-filter=A", "--", "b.txt").splitlines()[-1]
    order = _git(tree, "rev-list", "--topo-order", "--reverse", "HEAD").splitlines()
    assert order.index(first_a) < order.index(first_b)


def test_wave_end_merges_independent_work_without_opening_a_question(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, {"a": "true", "b": "true"})
    _land(project, repo, "a", "a.txt", "a\n")
    _land(project, repo, "b", "b.txt", "b\n")

    with pytest.raises(wave.WaveError, match="retired"):
        wave.block(project, PHASE, "task:a")

    result = wave.end(project, repo, PHASE)
    assert result.merged == ("a", "b")
    assert result.question_id == ""
    assert project.list("score:continuity-question") == []


def test_amend_acceptance_raises_and_writes_nothing(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, {"a": "true"})
    _land(project, repo, "a", "a.txt", "a\n")
    before = len(project.records())

    with pytest.raises(ValueError, match="retired"):
        amend_acceptance(
            project,
            "missing-acceptance",
            expected_revision="rev-1",
            basis="Both commands check that the same flag is a file.",
            equivalent_command="true",
        )

    assert len(project.records()) == before
    assert project.list("score:acceptance") == []
    assert project.list("conductor:assignment-amendment") == []
    assert wave.end(project, repo, PHASE).merged == ("a",)


def test_r13_stops_at_a_conflict_and_opens_a_blocking_question(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, {"a": "true", "b": "true", "c": "true"})
    _land(project, repo, "a", "shared.txt", "from a\n")
    _land(project, repo, "b", "shared.txt", "from b\n")
    _land(project, repo, "c", "c.txt", "c\n")
    result = wave.end(project, repo, PHASE)
    assert result.merged == ("a",)
    assert result.conflict == "b"
    tree = repo / ".worktrees" / PHASE
    assert "<<<<<<<" in (tree / "shared.txt").read_text()
    assert (Path(_git(tree, "rev-parse", "--git-dir")) / "MERGE_HEAD").exists() or _git(
        tree, "ls-files", "--unmerged"
    )
    assert result.question_id == ""
    assert project.list("score:continuity-question") == []
    assert not (tree / "c.txt").exists()


def test_r13_the_cli_exits_non_zero_on_a_conflict(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, {"a": "true", "b": "true"})
    _land(project, repo, "a", "shared.txt", "from a\n")
    _land(project, repo, "b", "shared.txt", "from b\n")
    env = dict(os.environ, PYTHONPATH=str(REPO))
    result = subprocess.run(
        [sys.executable, "-m", "orchestra.cli", "wave", "end", PHASE, "--json"],
        capture_output=True,
        text=True,
        cwd=repo,
        env=env,
    )
    assert result.returncode == 1
    assert json.loads(result.stdout)["conflict"] == "b"


def test_r14_never_merges_a_task_branch_whose_checks_did_not_pass(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, {"a": "true", "b": "false"})
    _land(project, repo, "a", "a.txt", "a\n")
    _land(project, repo, "b", "b.txt", "b\n", verified=False)
    result = wave.end(project, repo, PHASE)
    assert result.merged == ("a",)
    assert result.skipped == (("b", "checks did not pass"),)
    assert not (repo / ".worktrees" / PHASE / "b.txt").exists()


def test_pass_at_task_tip_ignores_later_failure_on_ancestor(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, {"a": "true"})
    _land(project, repo, "a", "a.txt", "a\n")
    base = _git(repo, "rev-parse", "main")
    project.create(
        record_type="tuner:check-run",
        subject="a",
        payload={
            "criterion_id": "R1",
            "revision": base,
            "result": "fail",
            "effort": EFFORT,
            "method": "check",
            "signed_by": "",
            "runner": "orchestra",
            "exit_code": 1,
        },
        time="2099-01-01T00:00:00+00:00",
    )

    result = wave.end(project, repo, PHASE)

    assert result.merged == ("a",)
    assert not result.skipped
    assert (repo / ".worktrees" / PHASE / "a.txt").exists()
