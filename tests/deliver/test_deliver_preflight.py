from __future__ import annotations

from pathlib import Path

import pytest
from deliver_support import BLUEPRINT_BODY, PHASE, add_blueprint, git, make_world

from orchestra.canon.project import Project
from orchestra.stage.deliver import preflight
from orchestra.tools.sandbox import SandboxProbe


def _snapshot(project: Project) -> list[tuple[str, str]]:
    return sorted((record["id"], record["revision"]) for record in project.records())


def _refusal(project: Project, repo: Path) -> str:
    before = _snapshot(project)
    with pytest.raises(preflight.Refused) as refused:
        preflight.prepare(project, repo, PHASE)
    assert _snapshot(project) == before
    return str(refused.value)


def test_a_phase_without_a_blueprint_is_refused_and_names_plan(tmp_path: Path) -> None:
    project, repo = make_world(tmp_path, blueprint=False)

    message = _refusal(project, repo)

    assert "no active score:blueprint" in message
    assert "`plan ph`" in message
    assert not (repo / ".worktrees").exists()


def test_a_phase_without_work_items_is_refused(tmp_path: Path) -> None:
    project, repo = make_world(tmp_path, items={})

    assert "no work items" in _refusal(project, repo)


def test_a_failing_blueprint_check_names_each_problem(tmp_path: Path) -> None:
    project, repo = make_world(tmp_path, blueprint=False)
    add_blueprint(
        project,
        BLUEPRINT_BODY.replace("### Non-goals\n\n- none\n", "").replace(
            "- **R1:** It works.", "- **R1:** It works.\n- **R2:** It is fast."
        ),
    )

    message = _refusal(project, repo)

    assert "missing section ### Non-goals" in message
    assert "no work item carries R2" in message


def test_an_unknown_phase_is_refused(tmp_path: Path) -> None:
    project, repo = make_world(tmp_path)

    with pytest.raises(preflight.Refused, match="'nope' not found"):
        preflight.prepare(project, repo, "nope")


def test_a_phase_without_a_landing_section_is_refused(tmp_path: Path) -> None:
    project, repo = make_world(tmp_path, landing=False)

    assert _refusal(project, repo) == "phase 'ph' has no ## Landing section; run `align` to add it"


def test_a_ready_phase_gets_a_new_worktree_on_its_branch(tmp_path: Path) -> None:
    project, repo = make_world(tmp_path)

    ready = preflight.prepare(project, repo, PHASE)

    assert ready.place.worktree == repo / ".worktrees" / PHASE
    assert git(ready.place.worktree, "symbolic-ref", "--short", "HEAD") == "phase/ph"
    assert ready.blueprint.requirements == ("R1",)


def test_an_existing_phase_worktree_is_reused(tmp_path: Path) -> None:
    project, repo = make_world(tmp_path)
    tree = preflight.prepare(project, repo, PHASE).place.worktree
    (tree / "kept.txt").write_text("kept\n")

    preflight.prepare(project, repo, PHASE)

    assert (tree / "kept.txt").read_text() == "kept\n"


def test_a_worktree_on_another_branch_is_refused(tmp_path: Path) -> None:
    project, repo = make_world(tmp_path)
    git(repo, "worktree", "add", "-q", "-b", "other", str(repo / ".worktrees" / PHASE), "main")

    assert "is on other, not phase/ph" in _refusal(project, repo)


def test_an_unavailable_sandbox_is_refused_unless_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        preflight,
        "probe_sandbox",
        lambda: SandboxProbe(False, None, "kernel too old"),
    )
    project, repo = make_world(tmp_path)

    message = _refusal(project, repo)
    assert "deliver sandbox is unavailable: kernel too old" in message
    assert "sandbox = 'off'" in message

    opt_out_project, opt_out_repo = make_world(
        tmp_path / "opt-out", config='[deliver]\nsandbox = "off"\n'
    )
    ready = preflight.prepare(opt_out_project, opt_out_repo, PHASE)
    assert ready.place.worktree == opt_out_repo / ".worktrees" / PHASE


def test_a_missing_sandbox_writable_path_is_refused_in_preflight(tmp_path: Path) -> None:
    missing = tmp_path / "no-such-cache"
    project, repo = make_world(
        tmp_path / "required",
        config=f'[deliver]\nsandbox_writable_paths = ["{missing}"]\n',
    )

    message = _refusal(project, repo)
    assert "deliver.sandbox_writable_paths path does not exist" in message
    assert str(missing) in message

    off_project, off_repo = make_world(
        tmp_path / "off",
        config=f'[deliver]\nsandbox = "off"\nsandbox_writable_paths = ["{missing}"]\n',
    )
    ready = preflight.prepare(off_project, off_repo, PHASE)
    assert ready.place.worktree == off_repo / ".worktrees" / PHASE
