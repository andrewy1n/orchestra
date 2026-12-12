from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from canon_support import REPO, create, make_project

from orchestra.canon.check_run import read_check_runs
from orchestra.canon.project import Project
from orchestra.canon.sections import body_sections
from orchestra.conductor.tasks import land_task, wave
from orchestra.conductor.tasks.close import task_close
from orchestra.conductor.tasks.close.task_close import CloseApproval, CloseRefusal
from orchestra.conductor.tasks.task_checks import run_task_checks
from orchestra.conductor.verification.requirements import requirement_status, verified_requirements
from orchestra.score.planning.blueprint import compute_contract_sha256
from orchestra.score.planning.work_item import WorkItem, read_work_item

PHASE = "ph"
EFFORT = "ef"
PHASE_BODY = (
    "## Problem\n\np\n\n## Requirements\n\nR1: It works.\n\n## Approach\n\na\n\n"
    "## Exit criteria\n\ne\n\n"
    "## Landing\n\nbranch: phase/ph\nworktree: <repo>/.worktrees/ph\nbase: main\n"
)
EVIDENCE = {
    "subject": "a",
    "kind": "deliver",
    "result": "pass",
    "verdict": "pass",
    "evidence": "ran the acceptance",
}


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


def _world(tmp_path: Path, *, verified: bool = True) -> tuple[Project, Path]:
    from orchestra.conductor.tasks import wave

    project = make_project(tmp_path)
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / "base.txt").write_text("base\n")
    _git(tmp_path, "add", "base.txt")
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
    create(
        project,
        "score:work-item",
        "a",
        {
            "title": "a",
            "phase": PHASE,
            "kind": "deliver",
            "assignee": "",
            "effort": EFFORT,
            "executor": "inline",
            "requirements": ["R1"],
        },
        "## Description\n\nR1: It works.\n\n## Approach\n\nDo it.",
    )
    wave.start(project, tmp_path, PHASE)
    if verified:
        tree = tmp_path / ".worktrees" / "ph--a"
        create(
            project,
            "tuner:check-run",
            "a",
            {
                "criterion_id": "R1",
                "revision": _git(tree, "rev-parse", "HEAD"),
                "result": "pass",
                "effort": EFFORT,
                "phase": PHASE,
                "method": "check",
                "signed_by": "",
                "runner": "orchestra",
            },
        )
    return project, tmp_path


def _evidence(tmp_path: Path) -> Path:
    path = tmp_path / "evidence.json"
    path.write_text(json.dumps(EVIDENCE))
    return path


def _land(project: Project, repo: Path, tmp_path: Path) -> task_close.Closure:
    landed = land_task.land(project, repo, "a", _evidence(tmp_path))
    verified = verified_requirements(
        requirement_status(project.records(), landed.phase, head=landed.revision)
    )
    return task_close.close(project, landed, verified)


def _state(project: Project) -> str:
    return project.resolve("score:work-item", "a")["lifecycle_state"]


def _land_cli(repo: Path, evidence: Path) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, PYTHONPATH=str(REPO))
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "orchestra.cli",
            "task",
            "land",
            "a",
            "--evidence",
            str(evidence),
            "--json",
        ],
        capture_output=True,
        text=True,
        cwd=repo,
        env=env,
    )


def test_r16_closes_the_task_through_the_cli_when_the_decision_approves(tmp_path: Path) -> None:
    project, repo = _world(tmp_path)
    result = _land_cli(repo, _evidence(tmp_path))
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["state"] == "done"
    assert _state(project) == "done"


def test_r16_closes_from_the_requirement_check_without_asking_decide_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo = _world(tmp_path)
    calls: list[object] = []

    def approve(*args: object, **kwargs: object) -> CloseApproval:
        calls.append((args, kwargs))
        return CloseApproval()

    monkeypatch.setattr(task_close, "decide_close", approve)
    closure = _land(project, repo, tmp_path)
    assert closure.state == "done"
    assert calls == []
    assert project.list("score:acceptance") == []
    assert _state(project) == "done"


def test_r16_leaves_no_second_copy_of_the_gates_in_task_close() -> None:
    assert not hasattr(task_close, "_policy_problem")
    assert not hasattr(task_close, "_red_check_run")


def test_r17_an_unverified_requirement_keeps_the_task_in_progress(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, verified=False)
    closure = _land(project, repo, tmp_path)
    assert closure.state == "in_progress"
    assert closure.reasons == ("requirements not verified: R1",)
    assert _state(project) == "in_progress"


def test_r17_a_refusing_decide_close_is_not_consulted_without_acceptance_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo = _world(tmp_path)

    def refuse(*_args: object, **_kwargs: object) -> CloseRefusal:
        return CloseRefusal("the decision says no")

    monkeypatch.setattr(task_close, "decide_close", refuse)
    closure = _land(project, repo, tmp_path)
    assert closure.state == "done"
    assert closure.reasons == ()
    assert _state(project) == "done"


def _scoped_task(
    tmp_path: Path, *, python_command: str = "echo ran-py > py.marker", cache: str = ""
) -> tuple[Project, Path, str]:
    project = make_project(tmp_path)
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / "orchestra.toml").write_text(
        '[verify.unit]\nrunner = ["true", "{tests}", "{report}"]\n\n'
        '[checks.py-only]\nkind = "static"\nscope = ["**/*.py"]\n'
        f'command = "{python_command}"\n{cache}\n'
        '[checks.js-only]\nkind = "static"\nscope = ["**/*.js"]\ncommand = "false"\n\n'
        '[checks.phase-suite]\nkind = "dynamic"\ncommand = "false"\n\n'
        '[levels.task]\ntrigger = "task-close"\nbudget = 60\nchecks = ["py-only", "js-only"]\n\n'
        '[levels.phase]\ntrigger = "phase-verify"\nbudget = 120\nchecks = ["phase-suite"]\n',
        encoding="utf-8",
    )
    _git(tmp_path, "add", "orchestra.toml")
    _git(tmp_path, "commit", "-qm", "base")
    _git(tmp_path, "branch", "-M", "main")
    create(project, "score:effort", EFFORT, {"goal": "g", "kind": "deliver"})
    create(
        project,
        "score:phase",
        PHASE,
        {"title": "Ph", "ordinal": 1, "effort": EFFORT},
        PHASE_BODY,
    )
    bp_body = "## Contract\n\n- **R1:** It works.\n\n## Implementation Plan\n\nBuild.\n"
    create(
        project,
        "score:blueprint",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "domain": "general",
            "requirements": ["R1"],
            "contract_sha256": compute_contract_sha256(body_sections(bp_body)["Contract"]),
        },
        bp_body,
    )
    _git(tmp_path, "branch", f"phase/{PHASE}", "main")
    (tmp_path / ".worktrees").mkdir()
    _git(tmp_path, "worktree", "add", "-q", str(tmp_path / ".worktrees" / PHASE), f"phase/{PHASE}")
    create(
        project,
        "score:work-item",
        "a",
        {
            "title": "a",
            "phase": PHASE,
            "kind": "deliver",
            "assignee": "agent",
            "effort": EFFORT,
            "requirements": ["R1"],
            "depends_on": [],
        },
        "## Description\n\nd\n\n## Approach\n\na\n",
    )
    wave.start(project, tmp_path, PHASE)
    tree = tmp_path / ".worktrees" / "ph--a"
    (tree / "app.py").write_text("x = 1\n", encoding="utf-8")
    _git(tree, "add", "app.py")
    _git(tree, "commit", "-qm", "touch py only")
    return project, tree, _git(tree, "rev-parse", "HEAD")


def _check_run_ids(project: Project) -> list[object]:
    return [
        r["payload"].get("check")
        for r in project.records()
        if r["record_type"] == "tuner:check-run"
    ]


def _item(project: Project) -> WorkItem:
    return read_work_item(project.resolve("score:work-item", "a"))


def test_task_checks_run_only_task_plan_obligations_matching_changed_paths(
    tmp_path: Path,
) -> None:
    project, tree, rev = _scoped_task(tmp_path)

    reasons = run_task_checks(
        project,
        tree,
        phase=PHASE,
        effort=EFFORT,
        base=f"phase/{PHASE}",
        revision=rev,
        work_item=_item(project),
    )

    assert reasons == ()
    assert (tree / "py.marker").is_file()
    assert _check_run_ids(project) == ["py-only"]


def test_task_checks_record_flaky_passes_and_only_reuse_stable_passes(tmp_path: Path) -> None:
    project, tree, rev = _scoped_task(
        tmp_path,
        python_command="echo ran >> py.marker; test $(wc -l < py.marker) -gt 1",
        cache='cache = true\nretries = 1\ninputs = ["**/*.py"]\n',
    )

    for _ in range(3):
        assert (
            run_task_checks(
                project,
                tree,
                phase=PHASE,
                effort=EFFORT,
                base=f"phase/{PHASE}",
                revision=rev,
                work_item=_item(project),
            )
            == ()
        )

    runs = read_check_runs(project.list("tuner:check-run"))
    (flaky,) = [run for run in runs if run.flaky is True]
    (stable,) = [run for run in runs if run.flaky is False and run.reused_from is None]
    (reused,) = [run for run in runs if run.reused_from is not None]
    assert flaky.reused_from is None
    assert reused.reused_from == stable.id
    assert reused.result == "pass"
    assert (tree / "py.marker").read_text() == "ran\n" * 3


@pytest.mark.parametrize(
    ("phase", "base", "reason"),
    [
        (PHASE, "no-such-ref", "task checks: changed paths unavailable:"),
        ("no-such-phase", f"phase/{PHASE}", "task checks: phase 'no-such-phase' not found"),
    ],
)
def test_task_checks_refuse_and_run_nothing_when_plan_inputs_are_unavailable(
    tmp_path: Path, phase: str, base: str, reason: str
) -> None:
    project, tree, rev = _scoped_task(tmp_path)

    (refusal,) = run_task_checks(
        project,
        tree,
        phase=phase,
        effort=EFFORT,
        base=base,
        revision=rev,
        work_item=_item(project),
    )

    assert refusal.startswith(reason)
    assert not (tree / "py.marker").exists()
    assert _check_run_ids(project) == []
