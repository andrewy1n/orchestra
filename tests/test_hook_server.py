"""The resident hook-stop server answers like the in-process hook and fails loudly."""

import io
import json
import os
import subprocess
import sys
from collections.abc import Generator
from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort

from orchestra.canon.backend import open_backend
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject
from orchestra.stage import hook_client, hook_server, hooks
from orchestra.stage.hook_client import HookServerError


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    monkeypatch.setenv("ORCHESTRA_BASELINE_DIR", str(tmp_path / "baselines"))
    monkeypatch.delenv("CANON_STORE", raising=False)
    project = make_project(tmp_path / "repo")
    seed_effort(project, "alpha")
    return project


@pytest.fixture
def server_on(monkeypatch: pytest.MonkeyPatch) -> Generator[None]:
    monkeypatch.setenv(hook_client.SERVER_ENV, "on")
    yield
    hook_client.shutdown_server()


def _stop_through_cli(repo: Project, stdin: JsonObject) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "orchestra.cli", "hook-stop", "--claude"],
        cwd=repo.project_root,
        env=dict(os.environ),
        input=json.dumps(stdin),
        text=True,
        capture_output=True,
        check=False,
    )


@pytest.mark.usefixtures("server_on")
def test_a_stop_through_the_server_matches_the_in_process_stop(repo: Project) -> None:
    stdin: JsonObject = {"cwd": str(repo.project_root), "session_id": "s1"}
    hooks.cmd_start(hooks.CLAUDE, stdin)
    area = create(repo, "composer:area", "broken", {"title": "Broken"})
    open_backend(repo.store_path).write_record(
        {**area, "payload": {}}, expected_revision=area["revision"]
    )
    expected = hooks.cmd_stop(hooks.CLAUDE, stdin)
    assert expected is not None and expected["decision"] == "block"

    served = _stop_through_cli(repo, stdin)

    assert served.returncode == 0, served.stderr
    assert json.loads(served.stdout) == expected
    assert hook_client.exchange(hook_client.socket_path(), {"op": "ping"}, 5.0) == {"ok": True}


@pytest.mark.usefixtures("server_on")
def test_a_clean_store_stops_through_the_server_with_an_empty_result(repo: Project) -> None:
    stdin: JsonObject = {"cwd": str(repo.project_root), "session_id": "s2"}
    first = _stop_through_cli(repo, stdin)
    second = _stop_through_cli(repo, stdin)

    assert (first.returncode, json.loads(first.stdout)) == (0, {})
    assert (second.returncode, json.loads(second.stdout)) == (0, {})


@pytest.mark.usefixtures("repo")
def test_a_server_that_cannot_start_blocks_the_stop_and_does_not_run_the_hook(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(hook_client.SERVER_ENV, "on")

    def unavailable() -> Path:
        raise HookServerError("hook server exited with code 1; see server.log")

    def unexpected_run(command: str, flag: str, stdin: io.StringIO) -> int:
        pytest.fail("the hook ran in process")

    monkeypatch.setattr(hook_client, "ensure_server", unavailable)
    monkeypatch.setattr(hooks, "run", unexpected_run)
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))

    assert hook_client.run(["hook-stop", "--claude"]) == 0

    reply = json.loads(capsys.readouterr().out)
    assert reply["decision"] == "block"
    assert "hook server unavailable: hook server exited with code 1" in reply["reason"]


def test_the_off_switch_and_other_argument_shapes_skip_the_server(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(hook_client.SERVER_ENV, "off")
    assert hook_client.run(["hook-stop", "--claude"]) is None
    monkeypatch.setenv(hook_client.SERVER_ENV, "on")
    assert hook_client.run(["hook-stop"]) is None
    assert hook_client.run(["hook-stop", "--opencode"]) is None
    assert hook_client.run(["hook-stop", "--claude", "--extra"]) is None
    assert hook_client.run(["hook-start", "--claude"]) is None


def test_a_code_change_selects_a_new_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package = tmp_path / "orchestra"
    package.mkdir()
    module = package / "a.py"
    module.write_text("x = 1\n")
    monkeypatch.setattr(hook_client, "_PACKAGE_ROOT", package)
    before = hook_client.code_fingerprint()
    module.write_text("x = 2\n")
    os.utime(module, ns=(1, module.stat().st_mtime_ns + 1_000_000))

    assert hook_client.code_fingerprint() != before


def test_a_request_runs_with_the_client_environment_and_leaves_the_server_unchanged(
    repo: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    environment_before = dict(os.environ)
    directory_before = Path.cwd()
    seen: dict[str, str] = {}

    def _observe() -> int:
        seen["marker"] = os.environ.get("HOOK_SERVER_MARKER", "")
        seen["cwd"] = str(Path.cwd())
        print("answered")
        return 0

    monkeypatch.setattr(hooks, "run", lambda _command, _flag, _stdin: _observe())
    reply = hook_server._run(
        {
            "command": "hook-stop",
            "flag": "--claude",
            "stdin": "{}",
            "cwd": str(repo.project_root),
            "env": {**os.environ, "HOOK_SERVER_MARKER": "from-client"},
        }
    )

    assert reply == {"stdout": "answered\n", "stderr": "", "exit": 0}
    assert seen == {"marker": "from-client", "cwd": str(repo.project_root.resolve())}
    assert dict(os.environ) == environment_before
    assert Path.cwd() == directory_before
