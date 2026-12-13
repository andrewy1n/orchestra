from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from canon_support import make_project, seed_effort

from orchestra import cli

HOOKS = (("hook-start", "--claude"), ("hook-stop", "--claude"), ("hook-edit", "--claude"))


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("ORCHESTRA_BASELINE_DIR", str(tmp_path / "baselines"))
    monkeypatch.delenv("CANON_STORE", raising=False)
    project = make_project(tmp_path / "repo")
    seed_effort(project, "alpha")
    (tmp_path / "repo" / "orchestra.toml").write_text("not toml [")
    return tmp_path / "repo"


def _run(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    repo: Path,
    command: str,
    flag: str,
) -> tuple[int, str]:
    data = {"cwd": str(repo), "session_id": "s", "tool_input": {"file_path": "a.py"}}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(data)))
    code = cli.main([command, flag])
    return code, capsys.readouterr().out


@pytest.mark.parametrize(("command", "flag"), HOOKS)
def test_a_hook_does_nothing_inside_an_agent_job(
    command: str,
    flag: str,
    repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("ORCHESTRA_JOB", "1")

    assert _run(monkeypatch, capsys, repo, command, flag) == (0, "")
    assert not (tmp_path / "baselines").exists()


@pytest.mark.parametrize(("command", "flag"), HOOKS)
def test_a_hook_answers_outside_an_agent_job(
    command: str,
    flag: str,
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("ORCHESTRA_JOB", raising=False)

    code, out = _run(monkeypatch, capsys, repo, command, flag)

    assert code == 0
    assert out.strip()
