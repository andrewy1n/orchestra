"""Task close records a flaky pass and reuses only a later stable pass."""

from __future__ import annotations

import subprocess
from pathlib import Path

from canon_support import create, make_project

from orchestra.canon.check_run import read_check_runs
from orchestra.canon.project import Project
from orchestra.canon.sections import body_sections
from orchestra.conductor.tasks import wave
from orchestra.conductor.tasks.task_checks import run_task_checks
from orchestra.score.planning.blueprint import compute_contract_sha256
from orchestra.score.planning.work_item import WorkItem, read_work_item

PHASE = "ph"
EFFORT = "ef"
PHASE_BODY = (
    "## Problem\n\np\n\n## Requirements\n\nR1: It works.\n\n## Approach\n\na\n\n"
    "## Exit criteria\n\ne\n\n"
    "## Landing\n\nbranch: phase/ph\nworktree: <repo>/.worktrees/ph\nbase: main\n"
)


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


def _item(project: Project) -> WorkItem:
    return read_work_item(project.resolve("score:work-item", "a"))


def test_task_checks_record_flaky_passes_and_only_reuse_stable_passes(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / "orchestra.toml").write_text(
        '[verify.unit]\nrunner = ["true", "{tests}", "{report}"]\n\n'
        '[checks.py-only]\nkind = "static"\nscope = ["**/*.py"]\n'
        'command = "echo ran >> py.marker; test $(wc -l < py.marker) -gt 1"\n'
        'cache = true\nretries = 1\ninputs = ["**/*.py"]\n\n'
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
    blueprint = "## Contract\n\n- **R1:** It works.\n\n## Implementation Plan\n\nBuild.\n"
    create(
        project,
        "score:blueprint",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "domain": "general",
            "requirements": ["R1"],
            "template_version": 1,
            "contract_sha256": compute_contract_sha256(body_sections(blueprint)["Contract"]),
        },
        blueprint,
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
    revision = _git(tree, "rev-parse", "HEAD")

    for _ in range(3):
        assert (
            run_task_checks(
                project,
                tree,
                phase=PHASE,
                effort=EFFORT,
                base=f"phase/{PHASE}",
                revision=revision,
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
