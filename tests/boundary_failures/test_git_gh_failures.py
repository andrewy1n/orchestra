from __future__ import annotations

import json
import os
import shlex
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort
from conductor_support import PHASE, Cli, Phase, _land_args, _packet, _review_repo_head, seed

from orchestra.canon.project import Project
from orchestra.cli import main
from orchestra.conductor.tasks import wave
from orchestra.tools import Git
from tests.conftest import git

GIT_STDERR = "fatal: injected git failure"
GH_STDERR = "gh: injected failure (HTTP 403)"
URL = "https://github.com/o/r/pull/7"

Inject = Callable[[str, str, str], None]


@pytest.fixture
def fail_tool(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Inject:
    directory = tmp_path_factory.mktemp("tools")

    def inject(name: str, fragment: str, stderr: str) -> None:
        real = shutil.which("git")
        assert real is not None
        otherwise = f'exec {shlex.quote(real)} "$@"' if name == "git" else _fake_gh()
        code = 128 if name == "git" else 1
        script = directory / name
        script.write_text(
            "#!/bin/sh\n"
            f'case "$*" in *{shlex.quote(fragment)}*) '
            f"echo {shlex.quote(stderr)} >&2; exit {code};; esac\n"
            f"{otherwise}\n",
            encoding="utf-8",
        )
        script.chmod(0o755)
        monkeypatch.setenv("PATH", f"{directory}{os.pathsep}{os.environ['PATH']}")

    return inject


def _fake_gh() -> str:
    pull = json.dumps({"number": 7, "url": URL})
    return (
        'case "$1 $2" in\n'
        '"--version ") echo "gh version 2.60.0";;\n'
        '"pr list") echo "[]";;\n'
        f'"pr create") echo {shlex.quote(URL)};;\n'
        f'"pr view") echo {shlex.quote(pull)};;\n'
        "*) exit 99;;\n"
        "esac"
    )


@pytest.fixture
def phase(store: Path, cli: Cli, tmp_path: Path) -> Phase:
    phase = seed(store, cli)
    with (phase.repo / "orchestra.toml").open("a", encoding="utf-8") as policy:
        policy.write('\n[land]\nadapter = "github-pr"\nmerge = "human"\n')
    git(phase.repo, "add", "orchestra.toml")
    git(phase.repo, "commit", "-qm", "land policy")
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    git(phase.repo, "remote", "add", "origin", str(remote))
    _review_repo_head(phase)
    _packet(phase)
    return phase


def _records(phase: Phase, record_type: str) -> list[object]:
    result = phase.cli("list", "--type", record_type)
    assert result.returncode == 0, result.stdout + result.stderr
    records: list[object] = json.loads(result.stdout)["records"]
    return records


@pytest.mark.parametrize("fragment", ["status --porcelain", "push --set-upstream"])
def test_land_reports_git_stderr(
    phase: Phase, fail_tool: Inject, capsys: pytest.CaptureFixture[str], fragment: str
) -> None:
    fail_tool("gh", "never-matches", "")
    fail_tool("git", fragment, GIT_STDERR)

    assert main(_land_args(phase)) != 0
    assert GIT_STDERR in capsys.readouterr().err


def test_gate_reports_git_stderr_when_the_review_diff_fails(
    phase: Phase, fail_tool: Inject, capsys: pytest.CaptureFixture[str]
) -> None:
    fail_tool("git", "diff --name-only", GIT_STDERR)

    assert main(["gate", PHASE, "--cwd", str(phase.repo), "--store", str(phase.store)]) != 0
    captured = capsys.readouterr()
    assert GIT_STDERR in captured.err
    assert "reviewer-pass-at-head" not in captured.out


def test_gate_reports_git_stderr_when_the_base_comparison_fails(
    phase: Phase, fail_tool: Inject, capsys: pytest.CaptureFixture[str]
) -> None:
    reviewed = Git(phase.repo).head()
    (phase.repo / "later.txt").write_text("later\n")
    git(phase.repo, "switch", "-qc", "later")
    git(phase.repo, "add", "later.txt")
    git(phase.repo, "commit", "-qm", "later work")
    fail_tool("git", f"..{reviewed}", GIT_STDERR)

    assert main(["gate", PHASE, "--cwd", str(phase.repo), "--store", str(phase.store)]) != 0
    captured = capsys.readouterr()
    assert GIT_STDERR in captured.err
    assert "reviewer-pass-at-head" not in captured.out


@pytest.mark.parametrize("fragment", ["--version", "pr list", "pr create", "pr view", "pr checks"])
def test_land_reports_a_gh_failure_and_records_no_observation(
    phase: Phase, fail_tool: Inject, capsys: pytest.CaptureFixture[str], fragment: str
) -> None:
    fail_tool("gh", fragment, GH_STDERR)

    assert main(_land_args(phase)) != 0
    assert GH_STDERR in capsys.readouterr().err
    assert _records(phase, "conductor:ci-observation") == []
    assert _records(phase, "conductor:landing") == []


@pytest.fixture
def landed(tmp_path: Path) -> Project:
    project = make_project(tmp_path / "repo")
    seed_effort(project)
    phase = project.resolve("score:phase", "p1")
    project.update(phase["id"], body=f"{phase.get('body') or ''}\n\n## Landing\n")
    root = project.project_root
    with (root / "orchestra.toml").open("a", encoding="utf-8") as config:
        config.write('\n[merge_evidence]\nadapter = "github-actions"\n')
    git(root, "add", "orchestra.toml")
    git(root, "commit", "-qm", "CI evidence")
    create(
        project,
        "conductor:landing",
        "p1",
        {
            "phase": "p1",
            "effort": "alpha",
            "number": 7,
            "url": URL,
            "head_sha": Git(root).head(),
            "result": "success",
        },
    )
    git(root, "worktree", "add", "-q", "--detach", ".worktrees/p1")
    return project


@pytest.mark.parametrize(
    ("fragment", "stderr"),
    [
        ("--version", GH_STDERR),
        ("graphql", GH_STDERR),
        ("graphql", "gh: Service unavailable (HTTP 503)"),
        ("graphql", "gh: API rate limit exceeded (HTTP 403)"),
        ("graphql", 'Get "https://api.github.com/": net/http: TLS handshake timeout'),
    ],
)
def test_merge_evidence_reports_a_gh_failure_and_records_no_observation(
    landed: Project,
    fail_tool: Inject,
    capsys: pytest.CaptureFixture[str],
    fragment: str,
    stderr: str,
) -> None:
    fail_tool("gh", fragment, stderr)

    assert main(["merge-evidence", "--phase", "p1", "--cwd", str(landed.project_root)]) == 2
    captured = capsys.readouterr()
    assert stderr in captured.err
    assert not captured.out
    assert landed.list("conductor:ci-observation") == []


@pytest.fixture
def dispatched(tmp_path: Path) -> Project:
    project = make_project(tmp_path / "repo")
    root = project.project_root
    git(root, "branch", "-M", "main")
    git(root, "branch", "phase/ph", "main")
    git(root, "worktree", "add", "-q", ".worktrees/ph", "phase/ph")
    create(project, "score:effort", "ef", {"goal": "g", "kind": "deliver"})
    create(
        project,
        "score:phase",
        "ph",
        {"title": "Ph", "ordinal": 1, "effort": "ef", "weight": "light"},
        "## Problem\n\np\n\n## Approach\n\na\n\n## Exit criteria\n\ne\n\n"
        "## Requirements\n\nR1: It works.\n\n"
        "## Landing\n\nbranch: phase/ph\nbase: main\n",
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
            "requirements": ["R1"],
        },
        "## Description\n\nd\n\n## Approach\n\na",
    )
    wave.start(project, root, "ph")
    (root / ".worktrees/ph--a/a.txt").write_text("a\n")
    return project


def _task_land(project: Project) -> int:
    root = project.project_root
    evidence = root.parent / "evidence.json"
    evidence.write_text(
        json.dumps(
            {
                "subject": "a",
                "kind": "deliver",
                "result": "pass",
                "verdict": "pass",
                "evidence": "e",
            }
        )
    )
    return main(["task", "land", "a", "--evidence", str(evidence), "--cwd", str(root)])


@pytest.mark.parametrize("fragment", ["diff --cached", "status --porcelain -- .", "add -A"])
def test_task_land_reports_git_stderr_and_records_no_report(
    dispatched: Project, fail_tool: Inject, capsys: pytest.CaptureFixture[str], fragment: str
) -> None:
    fail_tool("git", fragment, GIT_STDERR)

    assert _task_land(dispatched) != 0
    assert GIT_STDERR in capsys.readouterr().err
    assert dispatched.list("conductor:execution-report") == []


def test_wave_end_reports_git_stderr_when_a_task_branch_cannot_be_read(
    dispatched: Project, fail_tool: Inject, capsys: pytest.CaptureFixture[str]
) -> None:
    task_tree = dispatched.project_root / ".worktrees/ph--a"
    git(task_tree, "add", "a.txt")
    git(task_tree, "commit", "-qm", "task")
    head = git(task_tree, "rev-parse", "HEAD").stdout.strip()
    create(
        dispatched,
        "tuner:check-run",
        "a-r1",
        {
            "criterion_id": "R1",
            "revision": head,
            "result": "pass",
            "effort": "ef",
            "phase": "ph",
            "method": "check",
            "signed_by": "",
        },
    )
    assert _task_land(dispatched) == 0
    capsys.readouterr()
    fail_tool("git", "rev-parse --verify --quiet refs/heads/task/ph/a", GIT_STDERR)

    assert main(["wave", "end", "ph", "--cwd", str(dispatched.project_root)]) != 0
    assert GIT_STDERR in capsys.readouterr().err
