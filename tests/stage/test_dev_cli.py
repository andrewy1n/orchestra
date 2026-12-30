from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

import orchestra.cli as cli

_SERVE = """\
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"ok"
        data = os.environ.get("ORCHESTRA_DEV_DATA")
        marker = os.path.join(data, "value.txt") if data else ""
        if marker and os.path.exists(marker):
            body = open(marker, "rb").read()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        print(format % args, flush=True)

host = os.environ["ORCHESTRA_DEV_HOST"]
port = int(os.environ["ORCHESTRA_DEV_PORT"])
ThreadingHTTPServer((host, port), Handler).serve_forever()
"""

_FAIL = """\
import sys
print("boom-from-service", flush=True)
raise SystemExit(3)
"""

_PREPARE = """\
import os
from pathlib import Path
Path(os.environ["ORCHESTRA_DEV_DATA"], "value.txt").write_text(os.environ["ORCHESTRA_DEV_SEED"])
"""


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True)


def _repo(tmp_path: Path, config: str) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "test")
    (root / "serve.py").write_text(_SERVE, encoding="utf-8")
    (root / "fail.py").write_text(_FAIL, encoding="utf-8")
    (root / "prepare.py").write_text(_PREPARE, encoding="utf-8")
    (root / "orchestra.toml").write_text(config, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "init")
    return root


def _base_config(**extra: str) -> str:
    idle = extra.get("idle", "")
    services = extra.get(
        "services",
        f"""
[dev.services.web]
argv = ["{sys.executable}", "serve.py"]
cwd = "."
depends_on = []
readiness = "http"
prepare = ["{sys.executable}", "prepare.py"]
""",
    )
    return (
        '[verify.unit]\nrunner = ["true", "{tests}", "{report}"]\n\n'
        "[dev]\n"
        'seed = "demo"\n'
        'preview = "web"\n'
        f"{idle}"
        f"{services}"
    )


def _run(root: Path, argv: list[str], monkeypatch: pytest.MonkeyPatch, state: Path) -> int:
    monkeypatch.chdir(root)
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    monkeypatch.delenv("ORCHESTRA_PINNED_CODE", raising=False)
    return cli.main(argv)


def test_dev_help_lists_runtime_verbs(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stop:
        cli.main(["dev", "--help"])
    assert stop.value.code == 0
    text = capsys.readouterr().out
    for verb in ("up", "status", "logs", "reset", "down", "doctor"):
        assert verb in text


def test_missing_dev_configuration_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _repo(tmp_path, '[verify.unit]\nrunner = ["true", "{tests}", "{report}"]\n')
    code = _run(root, ["dev", "up"], monkeypatch, tmp_path / "state")
    assert code == 1
    assert "missing [dev]" in capsys.readouterr().err


@pytest.mark.parametrize("value", ["0", "-1", "1.5", '"1800"'])
def test_invalid_idle_timeout_is_rejected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    value: str,
) -> None:
    root = _repo(tmp_path, _base_config(idle=f"idle_timeout = {value}\n"))
    code = _run(root, ["dev", "doctor"], monkeypatch, tmp_path / "state")
    captured = capsys.readouterr()
    assert code == 1
    assert "idle_timeout" in captured.out + captured.err


def test_idle_timeout_defaults_to_1800(tmp_path: Path) -> None:
    from orchestra.config.project_config import load_project_config

    root = _repo(tmp_path, _base_config())
    loaded = load_project_config(root)
    assert loaded.dev is not None
    assert loaded.dev.idle_timeout == 1800


def test_dependency_cycle_is_rejected_before_launch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    services = f"""
[dev.services.a]
argv = ["{sys.executable}", "serve.py"]
cwd = "."
depends_on = ["b"]
readiness = "tcp"

[dev.services.b]
argv = ["{sys.executable}", "serve.py"]
cwd = "."
depends_on = ["a"]
readiness = "tcp"
"""
    config = (
        '[verify.unit]\nrunner = ["true", "{tests}", "{report}"]\n\n'
        "[dev]\n"
        'preview = "a"\n'
        f"{services}"
    )
    root = _repo(tmp_path, config)
    code = _run(root, ["dev", "up"], monkeypatch, tmp_path / "state")
    assert code == 1
    assert "cycle" in capsys.readouterr().err


def test_invalid_cwd_is_rejected_before_launch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    services = f"""
[dev.services.web]
argv = ["{sys.executable}", "serve.py"]
cwd = "../outside"
depends_on = []
readiness = "tcp"
"""
    root = _repo(tmp_path, _base_config(services=services))
    code = _run(root, ["dev", "up"], monkeypatch, tmp_path / "state")
    assert code == 1
    err = capsys.readouterr().err
    assert "cwd" in err


def test_doctor_does_not_start_services(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _repo(tmp_path, _base_config())
    state = tmp_path / "state"
    code = _run(root, ["dev", "doctor", "--json"], monkeypatch, state)
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    status_code = _run(root, ["dev", "status", "--json"], monkeypatch, state)
    assert status_code == 0
    status = json.loads(capsys.readouterr().out)
    assert status["state"] == "stopped"


def test_up_status_logs_and_json_include_contract_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _repo(tmp_path, _base_config())
    state = tmp_path / "state"
    try:
        assert _run(root, ["dev", "up", "--json"], monkeypatch, state) == 0
        started = json.loads(capsys.readouterr().out)
        assert started["ok"] is True
        assert started["identity"]
        assert started["owner"] == "human"
        assert started["seed"] == "demo"
        assert started["preview_url"].startswith("http://127.0.0.1:")
        assert started["services"][0]["health"] == "healthy"
        assert _run(root, ["dev", "status"], monkeypatch, state) == 0
        human = capsys.readouterr().out
        assert started["identity"] in human
        assert "preview" in human
        assert _run(root, ["dev", "logs", "web", "--json"], monkeypatch, state) == 0
        logs = json.loads(capsys.readouterr().out)
        assert logs["logs"][0]["service"] == "web"
    finally:
        _run(root, ["dev", "down"], monkeypatch, state)


def test_failed_readiness_reports_service_reason_and_log_context(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    services = f"""
[dev.services.web]
argv = ["{sys.executable}", "fail.py"]
cwd = "."
depends_on = []
readiness = {{ kind = "tcp", timeout = 2 }}
"""
    root = _repo(tmp_path, _base_config(services=services))
    code = _run(root, ["dev", "up"], monkeypatch, tmp_path / "state")
    assert code == 1
    err = capsys.readouterr().err
    assert "web" in err
    assert "boom-from-service" in err


def test_reset_restores_seed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _repo(tmp_path, _base_config())
    state = tmp_path / "state"
    try:
        assert _run(root, ["dev", "up", "--json"], monkeypatch, state) == 0
        started = json.loads(capsys.readouterr().out)
        data = next((state / "orchestra" / "dev").iterdir()) / "data" / "value.txt"
        data.write_text("mutated", encoding="utf-8")
        assert _run(root, ["dev", "reset", "--json"], monkeypatch, state) == 0
        reset = json.loads(capsys.readouterr().out)
        assert reset["seed"] == "demo"
        assert data.read_text(encoding="utf-8") == "demo"
        assert started["identity"] == reset["identity"]
    finally:
        _run(root, ["dev", "down"], monkeypatch, state)
