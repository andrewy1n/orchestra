from __future__ import annotations

import json
import os
import shlex
import shutil
from pathlib import Path

import pytest
from conductor_support import Cli, Phase, _land_args, _packet, _review_repo_head, seed
from conftest import git

from orchestra.cli import main
from orchestra.tools import Git

GIT_STDERR = "fatal: injected git failure"
SIGNERS = ".tuner/allowed_signers"
SIGNERS_READ = f"show main:{SIGNERS}"
URL = "https://github.com/o/r/pull/7"


def _script(path: Path, body: str) -> None:
    path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    path.chmod(0o755)


def _fake_gh(directory: Path, head: str) -> None:
    pull = json.dumps({"number": 7, "url": URL, "headRefOid": head})
    checks = json.dumps([{"name": "ci", "state": "SUCCESS", "bucket": "pass"}])
    _script(
        directory / "gh",
        'case "$1 $2" in\n'
        '"--version ") echo "gh version 2.60.0";;\n'
        '"pr list") echo "[]";;\n'
        f'"pr create") echo {shlex.quote(URL)};;\n'
        f'"pr view") echo {shlex.quote(pull)};;\n'
        f'"pr checks") echo {shlex.quote(checks)};;\n'
        "*) exit 99;;\n"
        "esac",
    )


def _fail_git(directory: Path, fragment: str) -> None:
    real = shutil.which("git")
    assert real is not None
    _script(
        directory / "git",
        f'case "$*" in *{shlex.quote(fragment)}*) '
        f"echo {shlex.quote(GIT_STDERR)} >&2; exit 128;; esac\n"
        f'exec {shlex.quote(real)} "$@"',
    )


def _landable(store: Path, cli: Cli, tmp_path: Path, *, signers: bool) -> Phase:
    phase = seed(store, cli)
    with (phase.repo / "orchestra.toml").open("a", encoding="utf-8") as policy:
        policy.write('\n[land]\nadapter = "github-pr"\nmerge = "human"\n')
    git(phase.repo, "add", "orchestra.toml")
    if signers:
        (phase.repo / ".tuner").mkdir()
        (phase.repo / SIGNERS).write_text("", encoding="utf-8")
        git(phase.repo, "add", SIGNERS)
    git(phase.repo, "commit", "-qm", "land policy")
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    git(phase.repo, "remote", "add", "origin", str(remote))
    _review_repo_head(phase)
    _packet(phase)
    return phase


@pytest.fixture
def tools(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path_factory.mktemp("tools")
    monkeypatch.setenv("PATH", f"{directory}{os.pathsep}{os.environ['PATH']}")
    return directory


def _landings(phase: Phase) -> list[object]:
    result = phase.cli("list", "--type", "conductor:landing")
    assert result.returncode == 0, result.stdout + result.stderr
    records: list[object] = json.loads(result.stdout)["records"]
    return records


def test_land_fails_with_git_stderr_when_the_allowed_signers_read_fails(
    store: Path, cli: Cli, tmp_path: Path, tools: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    phase = _landable(store, cli, tmp_path, signers=True)
    _fake_gh(tools, Git(phase.repo).head())
    _fail_git(tools, SIGNERS_READ)

    code = main(_land_args(phase))

    err = capsys.readouterr().err
    assert code != 0, err
    assert GIT_STDERR in err
    assert "reuse disabled" not in err
    assert _landings(phase) == []


def test_land_disables_reuse_when_allowed_signers_is_absent_at_the_base(
    store: Path, cli: Cli, tmp_path: Path, tools: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    phase = _landable(store, cli, tmp_path, signers=False)
    _fake_gh(tools, Git(phase.repo).head())

    code = main(_land_args(phase))

    err = capsys.readouterr().err
    assert code == 0, err
    assert "reuse disabled: no allowed_signers at main" in err
    assert len(_landings(phase)) == 1


def test_land_disables_reuse_when_the_base_branch_is_missing_locally(
    store: Path, cli: Cli, tmp_path: Path, tools: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    phase = _landable(store, cli, tmp_path, signers=True)
    _fake_gh(tools, Git(phase.repo).head())
    git(phase.repo, "checkout", "-qb", "other")
    git(phase.repo, "branch", "-qD", "main")

    code = main(_land_args(phase))

    err = capsys.readouterr().err
    assert code == 0, err
    assert "reuse disabled: no allowed_signers at main" in err
    assert len(_landings(phase)) == 1


def test_land_fails_with_git_stderr_when_the_base_cannot_be_resolved(
    store: Path, cli: Cli, tmp_path: Path, tools: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    phase = _landable(store, cli, tmp_path, signers=True)
    _fake_gh(tools, Git(phase.repo).head())
    _fail_git(tools, "rev-parse --verify --quiet main^{commit}")

    code = main(_land_args(phase))

    err = capsys.readouterr().err
    assert code != 0, err
    assert GIT_STDERR in err
    assert _landings(phase) == []
