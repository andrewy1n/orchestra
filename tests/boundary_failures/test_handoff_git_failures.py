from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from conductor_support import EFFORT, HEAD, PHASE, Cli, Phase, ready_for_verify, seed
from conftest import git

from orchestra.canon.project import open_store

REPO = Path(__file__).resolve().parents[2]
GIT_STDERR = "fatal: injected git failure"
BRANCH = "phase/x"

Inject = Callable[[str, str], None]

BRANCH_READS = [
    pytest.param(("rev-parse", f"refs/heads/{BRANCH}"), id="rev-parse"),
    pytest.param(("cherry", "main"), id="cherry"),
]


@pytest.fixture
def fail_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Inject:
    def inject(command: str, operand: str) -> None:
        real = shutil.which("git")
        assert real is not None
        directory = tmp_path / "tools"
        directory.mkdir()
        script = directory / "git"
        script.write_text(
            "#!/bin/sh\n"
            f'if [ "$1" = {shlex.quote(command)} ]; then\n'
            '  for arg in "$@"; do\n'
            f'    case "$arg" in {shlex.quote(operand)}) '
            f"echo {shlex.quote(GIT_STDERR)} >&2; exit 128;; esac\n"
            "  done\n"
            "fi\n"
            f'exec {shlex.quote(real)} "$@"\n',
            encoding="utf-8",
        )
        script.chmod(0o755)
        monkeypatch.setenv("PATH", f"{directory}{os.pathsep}{os.environ['PATH']}")

    return inject


def _landed_phase(store: Path, cli: Cli, *states: str) -> Phase:
    phase = seed(store, cli, landing_lines=(f"Branch: {BRANCH}",))
    ready_for_verify(phase)
    _record_landing(phase)
    project = open_store(store)
    record = project.resolve("score:phase", PHASE)
    for state in states:
        record = project.update(record["id"], record_type="score:phase", transition=state)
    return phase


def _record_landing(phase: Phase) -> None:
    phase.create(
        "conductor:proof-packet",
        PHASE,
        {"phase": PHASE, "effort": EFFORT, "revision": HEAD, "base": "main", "kind": "claims"},
        "## Look\nl\n\n## Machine\nm\n\n## Attention\nnone\n\n## Diff\nno tree change\n",
    )
    phase.create(
        "conductor:landing",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "number": 7,
            "url": "https://github.com/o/r/pull/7",
            "head_sha": HEAD,
            "result": "success",
        },
    )


def _orchestra(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "orchestra.cli", *args],
        capture_output=True,
        text=True,
        cwd=cwd,
        env={**os.environ, "PYTHONPATH": str(REPO)},
    )


def _assert_git_failure(result: subprocess.CompletedProcess[str]) -> None:
    assert result.returncode != 0, result.stdout + result.stderr
    assert GIT_STDERR in result.stderr, result.stderr
    assert "Traceback" not in result.stderr, result.stderr


@pytest.mark.parametrize("read", BRANCH_READS)
def test_handoff_fails_when_git_cannot_read_a_done_phase_branch(
    store: Path, cli: Cli, fail_git: Inject, read: tuple[str, str]
) -> None:
    _landed_phase(store, cli, "in_progress", "done")
    fail_git(*read)

    _assert_git_failure(_orchestra(store, "handoff"))


@pytest.mark.parametrize("read", BRANCH_READS)
def test_handoff_fails_when_git_cannot_read_an_open_phase_branch(
    store: Path, cli: Cli, fail_git: Inject, read: tuple[str, str]
) -> None:
    _landed_phase(store, cli, "in_progress")
    fail_git(*read)

    _assert_git_failure(_orchestra(store, "handoff"))


@pytest.mark.parametrize("read", BRANCH_READS)
@pytest.mark.parametrize("name", ["plan", "status", "verification", "roadmap"])
def test_view_fails_when_git_cannot_read_an_open_phase_branch(
    store: Path, cli: Cli, fail_git: Inject, name: str, read: tuple[str, str]
) -> None:
    _landed_phase(store, cli, "in_progress")
    fail_git(*read)

    _assert_git_failure(_orchestra(store, "view", name))


@pytest.mark.parametrize(
    "removal",
    [
        pytest.param(("-D", BRANCH), id="missing-branch"),
        pytest.param(("-M", "main", "trunk"), id="missing-base"),
    ],
)
@pytest.mark.parametrize(
    ("states", "args"),
    [
        pytest.param(("in_progress", "done"), ("handoff",), id="done-handoff"),
        pytest.param(("in_progress",), ("handoff",), id="open-handoff"),
        pytest.param(("in_progress",), ("view", "plan"), id="open-plan"),
        pytest.param(("in_progress",), ("view", "status"), id="open-status"),
        pytest.param(("in_progress",), ("view", "verification"), id="open-verification"),
        pytest.param(("in_progress",), ("view", "roadmap"), id="open-roadmap"),
    ],
)
def test_command_succeeds_when_a_branch_or_base_is_missing(
    store: Path,
    cli: Cli,
    states: tuple[str, ...],
    args: tuple[str, ...],
    removal: tuple[str, ...],
) -> None:
    phase = _landed_phase(store, cli, *states)
    git(phase.repo, "branch", *removal).check_returncode()

    result = _orchestra(store, *args)

    assert result.returncode == 0, result.stdout + result.stderr
