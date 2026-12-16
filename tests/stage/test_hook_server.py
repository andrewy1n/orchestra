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


def test_a_refused_connection_leaves_the_socket_file_in_place(tmp_path: Path) -> None:
    import socket

    path = tmp_path / "a.sock"
    bound = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    bound.bind(str(path))

    assert hook_client.exchange(path, {"op": "ping"}, 1.0) is None
    assert path.exists()
    bound.close()


def test_a_second_server_for_the_same_socket_exits_and_leaves_the_first_running(
    repo: Project, server_on: None
) -> None:
    path = hook_client.ensure_server()
    follower = subprocess.run(
        [sys.executable, "-m", "orchestra.stage.hook_server", str(path)],
        env=dict(os.environ),
        capture_output=True,
        timeout=60,
        check=False,
    )

    assert follower.returncode == 0
    assert hook_client.exchange(path, {"op": "ping"}, 5.0) == {"ok": True}


def test_a_stale_socket_file_is_replaced_by_the_next_server(repo: Project, server_on: None) -> None:
    import socket

    path = hook_client.socket_path()
    hook_client.private_directory(path.parent)
    stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    stale.bind(str(path))
    stale.close()
    assert path.exists()

    assert hook_client.ensure_server() == path
    assert hook_client.exchange(path, {"op": "ping"}, 5.0) == {"ok": True}


def test_the_fingerprint_follows_file_content_even_when_size_and_mtime_stay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package = tmp_path / "orchestra"
    package.mkdir()
    module = package / "a.py"
    module.write_text("x = 1\n")
    stamp = module.stat().st_mtime_ns
    monkeypatch.setattr(hook_client, "_PACKAGE_ROOT", package)
    before = hook_client.code_fingerprint()
    module.write_text("x = 2\n")
    os.utime(module, ns=(stamp, stamp))

    assert hook_client.code_fingerprint() != before


def test_one_request_at_a_time_is_enforced(repo: Project) -> None:
    directory = str(repo.project_root)
    with (
        hook_server._client_process({}, directory),
        pytest.raises(RuntimeError, match="one request at a time"),
        hook_server._client_process({}, directory),
    ):
        pass


@pytest.mark.parametrize(
    "argv",
    [["hook-stop", "--opencode"], ["hook-stop", "--claude", "--extra"]],
)
def test_an_unexpected_shape_reaches_the_parser_and_runs_no_hook(
    argv: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from orchestra import cli

    monkeypatch.setenv(hook_client.SERVER_ENV, "on")

    def unexpected(*_args: object) -> int:
        pytest.fail("the hook ran")

    monkeypatch.setattr(hooks, "run", unexpected)
    monkeypatch.setattr(hook_client, "ensure_server", lambda: pytest.fail("a server started"))

    with pytest.raises(SystemExit) as stop:
        cli.main(argv)

    assert stop.value.code == 2


def test_a_bare_hook_stop_is_answered_by_the_server_as_cursor(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(hook_client.SERVER_ENV, "on")
    sent: list[dict[str, object]] = []

    def answer(_path: Path, payload: dict[str, object], _timeout: float) -> dict[str, object]:
        sent.append(payload)
        return {"stdout": "{}\n", "stderr": "", "exit": 0}

    monkeypatch.setattr(hook_client, "exchange", answer)
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))

    assert hook_client.run(["hook-stop"]) == 0
    assert sent[0]["flag"] == "--cursor"
    assert capsys.readouterr().out == "{}\n"
