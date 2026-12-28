from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest

from orchestra.conductor.dev import DevRuntime
from orchestra.conductor.dev.paths import environment_dir
from orchestra.conductor.dev.store import metadata_lock, read_metadata, write_metadata
from orchestra.tools.cli_tool import identify_process, process_start_time

_SERVE = """\
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(os.environ["ORCHESTRA_DEV_SERVICE"].encode())

    def log_message(self, format, *args):
        print(format % args, flush=True)

ThreadingHTTPServer(
    (os.environ["ORCHESTRA_DEV_HOST"], int(os.environ["ORCHESTRA_DEV_PORT"])),
    Handler,
).serve_forever()
"""

_WAIT_DEP = """\
import os
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

dep = os.environ["ORCHESTRA_DEV_SERVICE_DB_URL"]
for _ in range(50):
    try:
        urllib.request.urlopen(dep, timeout=0.2).read()
        break
    except Exception:
        time.sleep(0.05)
else:
    raise SystemExit("dependency not ready")

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"web")

    def log_message(self, format, *args):
        pass

ThreadingHTTPServer(
    (os.environ["ORCHESTRA_DEV_HOST"], int(os.environ["ORCHESTRA_DEV_PORT"])),
    Handler,
).serve_forever()
"""


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True)


def _repo(tmp_path: Path, name: str, config: str, files: dict[str, str]) -> Path:
    root = tmp_path / name
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "test")
    for filename, text in files.items():
        (root / filename).write_text(text, encoding="utf-8")
    (root / "orchestra.toml").write_text(config, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "init")
    return root


def _config(idle: int = 1800, extra: str = "") -> str:
    return (
        '[verify.unit]\nrunner = ["true", "{tests}", "{report}"]\n\n'
        f'[dev]\nidle_timeout = {idle}\npreview = "web"\n'
        f"{extra}"
        f"""
[dev.services.web]
argv = ["{sys.executable}", "serve.py"]
cwd = "."
depends_on = []
readiness = "http"
"""
    )


def _fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=2) as response:
        return response.read()


@pytest.fixture
def state_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    state = tmp_path / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    return state


def test_two_worktrees_get_distinct_loopback_endpoints(tmp_path: Path, state_home: Path) -> None:
    first = _repo(tmp_path, "one", _config(), {"serve.py": _SERVE})
    second = _repo(tmp_path, "two", _config(), {"serve.py": _SERVE})
    runtime_one = DevRuntime(first)
    runtime_two = DevRuntime(second)
    try:
        status_one = runtime_one.up()
        status_two = runtime_two.up()
        assert status_one.preview_url != status_two.preview_url
        assert _fetch(status_one.preview_url) == b"web"
        assert _fetch(status_two.preview_url) == b"web"
        port = status_one.services[0].port
        assert port is not None
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.5)
            with pytest.raises(OSError):
                sock.bind(("127.0.0.1", port))
    finally:
        runtime_one.down()
        runtime_two.down()
    _ = state_home


def test_repeated_up_reuses_the_same_environment(tmp_path: Path, state_home: Path) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE})
    runtime = DevRuntime(root)
    try:
        first = runtime.up()
        second = runtime.up()
        assert first.identity == second.identity
        assert first.preview_url == second.preview_url
        assert first.state == "healthy"
    finally:
        runtime.down()
    _ = state_home


def test_competing_up_calls_converge(tmp_path: Path, state_home: Path) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE})
    results: list[str] = []

    def start() -> None:
        results.append(DevRuntime(root).up().preview_url)

    threads = [threading.Thread(target=start) for _ in range(2)]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
        assert len(results) == 2
        assert results[0] == results[1]
    finally:
        DevRuntime(root).down()
    _ = state_home


def test_dependency_starts_before_dependent(tmp_path: Path, state_home: Path) -> None:
    extra = f"""
[dev.services.db]
argv = ["{sys.executable}", "serve.py"]
cwd = "."
depends_on = []
readiness = "http"
"""
    config = (
        '[verify.unit]\nrunner = ["true", "{tests}", "{report}"]\n\n'
        '[dev]\npreview = "web"\n'
        + extra
        + f"""
[dev.services.web]
argv = ["{sys.executable}", "wait.py"]
cwd = "."
depends_on = ["db"]
readiness = "http"
"""
    )
    root = _repo(tmp_path, "repo", config, {"serve.py": _SERVE, "wait.py": _WAIT_DEP})
    runtime = DevRuntime(root)
    try:
        status = runtime.up()
        names = [service.name for service in status.services]
        assert set(names) == {"db", "web"}
        assert _fetch(status.preview_url) == b"web"
        db = next(service for service in status.services if service.name == "db")
        web = next(service for service in status.services if service.name == "web")
        assert db.port != web.port
    finally:
        runtime.down()
    _ = state_home


def test_down_is_idempotent_and_releases_the_port(tmp_path: Path, state_home: Path) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE})
    runtime = DevRuntime(root)
    status = runtime.up()
    port = status.services[0].port
    assert port is not None
    runtime.down()
    runtime.down()
    deadline = time.time() + 3
    bound = False
    while time.time() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                time.sleep(0.05)
                continue
            bound = True
            break
    assert bound
    assert runtime.status().state == "stopped"
    _ = state_home


def test_idle_expiry_stops_human_session(tmp_path: Path, state_home: Path) -> None:
    root = _repo(tmp_path, "repo", _config(idle=1), {"serve.py": _SERVE})
    runtime = DevRuntime(root)
    status = runtime.up()
    time.sleep(2.5)
    assert runtime.status().state == "stopped"
    with pytest.raises(OSError):
        _fetch(status.preview_url)
    _ = state_home


def test_stale_record_does_not_kill_unrelated_process(tmp_path: Path, state_home: Path) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE})
    runtime = DevRuntime(root)
    runtime.up()
    runtime.down()
    victim = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        env_dir = environment_dir(root.resolve())
        metadata = read_metadata(env_dir) or {}
        start = process_start_time(victim.pid)
        assert start is not None
        metadata["state"] = "healthy"
        metadata["supervisor"] = {
            "pid": victim.pid,
            "start_time": start,
            "marker": "stale-marker",
            "pgid": victim.pid,
        }
        metadata["services"] = {
            "web": {
                "health": "healthy",
                "url": "http://127.0.0.1:9/",
                "port": 9,
                "log": "x",
                "identity": {
                    "pid": victim.pid,
                    "start_time": start,
                    "marker": "stale-marker",
                    "pgid": victim.pid,
                },
            }
        }
        write_metadata(env_dir, metadata)
        with pytest.raises(Exception, match="unresolved cleanup"):
            runtime.down()
        assert victim.poll() is None
        assert identify_process(victim.pid, "stale-marker") is None
    finally:
        victim.kill()
        victim.wait(timeout=5)
    _ = state_home


def test_reused_pid_does_not_block_cleanup(tmp_path: Path, state_home: Path) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE})
    runtime = DevRuntime(root)
    runtime.up()
    runtime.down()
    victim = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        env_dir = environment_dir(root.resolve())
        metadata = read_metadata(env_dir) or {}
        start = process_start_time(victim.pid)
        assert start is not None
        metadata["state"] = "healthy"
        metadata["supervisor"] = {
            "pid": victim.pid,
            "start_time": start + 99,
            "marker": "stale-marker",
            "pgid": victim.pid,
        }
        metadata["services"] = {
            "web": {
                "health": "healthy",
                "url": "http://127.0.0.1:9/",
                "port": 9,
                "log": "x",
                "identity": {
                    "pid": victim.pid,
                    "start_time": start + 99,
                    "marker": "stale-marker",
                    "pgid": victim.pid,
                },
            }
        }
        write_metadata(env_dir, metadata)
        stopped = runtime.down()
        assert stopped.state == "stopped"
        assert victim.poll() is None
        assert identify_process(victim.pid, "stale-marker") is None
    finally:
        victim.kill()
        victim.wait(timeout=5)
    _ = state_home


def test_status_and_logs_keep_a_failed_state(tmp_path: Path, state_home: Path) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE})
    runtime = DevRuntime(root)
    runtime.up()
    env_dir = environment_dir(root.resolve())
    metadata = read_metadata(env_dir)
    assert metadata is not None
    failed = dict(metadata)
    failed["state"] = "failed"
    failed["error"] = "a service exited"
    write_metadata(env_dir, failed)
    runtime._touch(env_dir)
    assert runtime.status().state == "failed"
    runtime.logs()
    recorded = read_metadata(env_dir)
    assert recorded is not None
    assert recorded["state"] == "failed"
    runtime.down()
    _ = state_home


def test_supervisor_waits_for_the_runtime_lock(tmp_path: Path, state_home: Path) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE})
    runtime = DevRuntime(root)
    runtime.up()
    env_dir = environment_dir(root.resolve())
    metadata = read_metadata(env_dir)
    assert metadata is not None
    services = metadata.get("services")
    assert isinstance(services, dict)
    web = services.get("web")
    assert isinstance(web, dict)
    identity = web.get("identity")
    assert isinstance(identity, dict)
    pid = identity.get("pid")
    assert type(pid) is int
    with metadata_lock(env_dir):
        os.kill(pid, 9)
        time.sleep(0.4)
        held = read_metadata(env_dir)
        assert held is not None
        assert held.get("state") == "healthy"
    deadline = time.time() + 3
    state = "healthy"
    while time.time() < deadline:
        current = read_metadata(env_dir)
        if current is not None and current.get("state") == "failed":
            state = "failed"
            break
        time.sleep(0.05)
    assert state == "failed"
    assert runtime.status().state == "failed"
    runtime.down()
    _ = state_home


def test_crash_recovery_stops_owned_children(tmp_path: Path, state_home: Path) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE})
    runtime = DevRuntime(root)
    status = runtime.up()
    metadata = read_metadata(environment_dir(root.resolve()))
    assert metadata is not None
    supervisor = metadata.get("supervisor")
    assert isinstance(supervisor, dict)
    pid = supervisor["pid"]
    assert type(pid) is int
    os.kill(pid, 9)
    time.sleep(0.2)
    recovered = runtime.status()
    assert recovered.state in {"stopped", "failed"}
    restarted = runtime.up()
    assert restarted.state == "healthy"
    assert _fetch(restarted.preview_url) == b"web"
    runtime.down()
    _ = status
    _ = state_home


def test_partial_start_rolls_back(tmp_path: Path, state_home: Path) -> None:
    extra = f"""
[dev.services.db]
argv = ["{sys.executable}", "serve.py"]
cwd = "."
depends_on = []
readiness = "http"

[dev.services.web]
argv = ["{sys.executable}", "-c", "raise SystemExit(4)"]
cwd = "."
depends_on = ["db"]
readiness = {{ kind = "tcp", timeout = 2 }}
"""
    config = (
        '[verify.unit]\nrunner = ["true", "{tests}", "{report}"]\n\n[dev]\npreview = "web"\n'
        + extra
    )
    root = _repo(tmp_path, "repo", config, {"serve.py": _SERVE})
    runtime = DevRuntime(root)
    with pytest.raises(Exception, match="web"):
        runtime.up()
    status = runtime.status()
    assert status.state in {"failed", "stopped"}
    db = next((service for service in status.services if service.name == "db"), None)
    if db is not None and db.port is not None:
        deadline = time.time() + 3
        bound = False
        while time.time() < deadline:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                try:
                    sock.bind(("127.0.0.1", db.port))
                except OSError:
                    time.sleep(0.05)
                    continue
                bound = True
                break
        assert bound
    runtime.down()
    _ = state_home
