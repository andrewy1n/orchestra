from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest

from orchestra.conductor.dev import DevError, DevRuntime, EnvironmentStatus
from orchestra.conductor.dev.confine import ConfineError, service_policy, wrap_service
from orchestra.conductor.dev.paths import environment_dir
from orchestra.conductor.dev.recover import recover_job_environments
from orchestra.conductor.dev.store import (
    metadata_lock,
    parse_identity,
    read_metadata,
    write_metadata,
)
from orchestra.config.project_config import load_project_config
from orchestra.tools import cli_tool
from orchestra.tools.cli_tool import (
    ProcessIdentity,
    identify_process,
    identity_matches,
    owned_processes,
    process_start_time,
)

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
    monkeypatch.delenv("ORCHESTRA_PINNED_CODE", raising=False)
    return state


def test_two_worktrees_get_distinct_loopback_endpoints(tmp_path: Path, state_home: Path) -> None:
    first = _repo(tmp_path, "one", _config(), {"serve.py": _SERVE})
    second = _repo(tmp_path, "two", _config(), {"serve.py": _SERVE})
    runtime_one = DevRuntime(first)
    runtime_two = DevRuntime(second)
    try:
        barrier = threading.Barrier(2)

        def start(runtime: DevRuntime) -> EnvironmentStatus:
            barrier.wait(timeout=10)
            return runtime.up()

        with ThreadPoolExecutor(max_workers=2) as pool:
            status_one, status_two = pool.map(start, (runtime_one, runtime_two))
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


def test_inspect_reports_no_owner_until_the_environment_starts(
    tmp_path: Path, state_home: Path
) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE})
    runtime = DevRuntime(root, owner="human")
    observed = runtime.inspect()
    assert observed.state == "stopped"
    assert observed.owner == ""
    _ = state_home


def test_inspect_does_not_renew_idle_activity(tmp_path: Path, state_home: Path) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE})
    runtime = DevRuntime(root)
    try:
        runtime.up()
        before = read_metadata(environment_dir(root))
        assert before is not None
        stamp = before["last_activity"]
        observed = runtime.inspect()
        logs = runtime.inspect_logs()
        after = read_metadata(environment_dir(root))
        assert observed.state == "healthy"
        assert logs
        assert after is not None
        assert after["last_activity"] == stamp
        runtime.status()
        touched = read_metadata(environment_dir(root))
        assert touched is not None
        assert touched["last_activity"] != stamp
    finally:
        runtime.down()
    _ = state_home


def test_restart_preserves_environment_data(tmp_path: Path, state_home: Path) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE})
    runtime = DevRuntime(root)
    try:
        runtime.up()
        marker = environment_dir(root) / "data" / "keep.txt"
        marker.write_text("kept", encoding="utf-8")
        restarted = runtime.restart()
        assert restarted.state == "healthy"
        assert marker.read_text(encoding="utf-8") == "kept"
    finally:
        runtime.down()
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


def test_inspect_keeps_the_recorded_setup_error(tmp_path: Path, state_home: Path) -> None:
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
    observed = runtime.inspect()
    assert observed.state == "failed"
    assert observed.error == "a service exited"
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


def _supervisor(env_dir: Path) -> tuple[ProcessIdentity, str]:
    metadata = read_metadata(env_dir)
    assert metadata is not None
    supervisor = parse_identity(metadata.get("supervisor"))
    assert supervisor is not None
    return supervisor, str(metadata["marker"])


def _record_supervisor(env_dir: Path, pid: int, offset: int) -> None:
    start = process_start_time(pid)
    assert start is not None
    with metadata_lock(env_dir):
        metadata = read_metadata(env_dir)
        assert metadata is not None
        metadata["supervisor"] = {
            "pid": pid,
            "start_time": start + offset,
            "marker": "stale-marker",
            "pgid": pid,
        }
        write_metadata(env_dir, metadata)


def test_up_stops_the_live_supervisor_of_a_failed_environment(
    tmp_path: Path, state_home: Path
) -> None:
    config = (
        '[verify.unit]\nrunner = ["true", "{tests}", "{report}"]\n\n[dev]\npreview = "web"\n'
        f"""
[dev.services.db]
argv = ["{sys.executable}", "serve.py"]
cwd = "."
depends_on = []
readiness = "http"

[dev.services.web]
argv = ["{sys.executable}", "serve.py"]
cwd = "."
depends_on = ["db"]
readiness = "http"
"""
    )
    root = _repo(tmp_path, "repo", config, {"serve.py": _SERVE})
    runtime = DevRuntime(root)
    try:
        runtime.up()
        env_dir = environment_dir(root.resolve())
        previous, previous_marker = _supervisor(env_dir)
        metadata = read_metadata(env_dir)
        assert metadata is not None
        services = metadata["services"]
        assert isinstance(services, dict)
        db = services["db"]
        assert isinstance(db, dict)
        db_identity = parse_identity(db.get("identity"))
        assert db_identity is not None
        os.kill(db_identity.pid, signal.SIGKILL)
        deadline = time.time() + 5
        while time.time() < deadline and runtime.status().state != "failed":
            time.sleep(0.05)
        assert runtime.status().state == "failed"
        assert identity_matches(previous)
        restarted = runtime.up()
        assert restarted.state == "healthy"
        assert not identity_matches(previous)
        assert owned_processes(previous_marker) == ()
        current, current_marker = _supervisor(env_dir)
        assert current_marker != previous_marker
        time.sleep(0.3)
        assert identity_matches(current)
        assert runtime.status().state == "healthy"
        assert _fetch(restarted.preview_url) == b"web"
    finally:
        runtime.down()
    _ = state_home


def test_up_refuses_to_restart_over_unresolved_cleanup(tmp_path: Path, state_home: Path) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE})
    runtime = DevRuntime(root)
    runtime.up()
    env_dir = environment_dir(root.resolve())
    previous, marker = _supervisor(env_dir)
    victim = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        _record_supervisor(env_dir, victim.pid, 0)
        with pytest.raises(DevError, match="unresolved cleanup"):
            runtime.up()
        assert victim.poll() is None
        assert not identity_matches(previous)
        assert owned_processes(marker) == ()
        recorded = read_metadata(env_dir)
        assert recorded is not None
        assert recorded["marker"] == marker
        assert recorded["state"] == "failed"
        with pytest.raises(DevError, match="unresolved cleanup"):
            runtime.up()
        assert victim.poll() is None
    finally:
        victim.kill()
        victim.wait(timeout=5)
        runtime.down()
    _ = state_home


def test_status_stops_a_supervisor_hidden_by_a_stale_identity(
    tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE})
    runtime = DevRuntime(root)
    status = runtime.up()
    env_dir = environment_dir(root.resolve())
    previous, marker = _supervisor(env_dir)
    victim = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        monkeypatch.setattr("orchestra.conductor.dev.runtime._STOP_WAIT", 1.0)
        _record_supervisor(env_dir, victim.pid, 99)
        os.kill(previous.pid, signal.SIGSTOP)
        assert runtime.status().state == "stopped"
        assert not identity_matches(previous)
        assert owned_processes(marker) == ()
        with pytest.raises(OSError):
            _fetch(status.preview_url)
        assert victim.poll() is None
    finally:
        victim.kill()
        victim.wait(timeout=5)
        runtime.down()
    _ = state_home


def test_startup_wait_timeout_rolls_back_with_service_logs(
    tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stalled = (
        "import os, time\n"
        "from pathlib import Path\n"
        "Path(os.environ['ORCHESTRA_DEV_DATA'], 'stalled.pid').write_text(str(os.getpid()))\n"
        "print('stalled-service-output', flush=True)\n"
        "time.sleep(60)\n"
    )
    config = (
        '[verify.unit]\nrunner = ["true", "{tests}", "{report}"]\n\n[dev]\npreview = "web"\n'
        f"""
[dev.services.db]
argv = ["{sys.executable}", "serve.py"]
cwd = "."
depends_on = []
readiness = "http"

[dev.services.web]
argv = ["{sys.executable}", "stalled.py"]
cwd = "."
depends_on = ["db"]
readiness = {{ kind = "tcp", timeout = 60 }}
"""
    )
    root = _repo(tmp_path, "repo", config, {"serve.py": _SERVE, "stalled.py": stalled})
    runtime = DevRuntime(root)
    monkeypatch.setattr("orchestra.conductor.dev.runtime._START_WAIT", 4.0)
    try:
        with pytest.raises(DevError) as caught:
            runtime.up()
        message = str(caught.value)
        assert "timed out" in message
        assert "service web (starting)" in message
        assert "stalled-service-output" in message
        env_dir = environment_dir(root.resolve())
        metadata = read_metadata(env_dir)
        assert metadata is not None
        assert metadata["state"] == "failed"
        assert metadata["supervisor"] is None
        assert owned_processes(str(metadata["marker"])) == ()
        stalled_pid = int((env_dir / "data" / "stalled.pid").read_text(encoding="utf-8"))
        assert not cli_tool.process_alive(stalled_pid)
        assert {service.health for service in runtime.status().services} == {"stopped"}
    finally:
        runtime.down()
    _ = state_home


def test_startup_timeout_during_preparation_stops_the_prepare_command(
    tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prepare = (
        "import time\n"
        "for index in range(200):\n"
        "    print(f'prepare-line-{index}')\n"
        "print('prepare-stalled', flush=True)\n"
        "time.sleep(60)\n"
    )
    config = _config() + f'prepare = ["{sys.executable}", "prepare.py"]\n'
    root = _repo(tmp_path, "repo", config, {"serve.py": _SERVE, "prepare.py": prepare})
    runtime = DevRuntime(root)
    monkeypatch.setattr("orchestra.conductor.dev.runtime._START_WAIT", 3.0)
    monkeypatch.setattr("orchestra.conductor.dev.runtime._STOP_WAIT", 1.0)
    try:
        with pytest.raises(DevError, match=r"service web \(preparing\)") as caught:
            runtime.up()
        message = str(caught.value)
        assert "prepare-stalled" in message
        assert "prepare-line-0\n" not in message
        assert len(message.splitlines()) < 100
        metadata = read_metadata(environment_dir(root.resolve()))
        assert metadata is not None
        assert owned_processes(str(metadata["marker"])) == ()
    finally:
        runtime.down()
    _ = state_home


def test_up_waits_for_a_late_supervisor_identity(
    tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE})
    hidden = {"count": 0}
    original = cli_tool.process_marker

    def late_marker(pid: int) -> str | None:
        if hidden["count"] < 5:
            hidden["count"] += 1
            return None
        return original(pid)

    runtime = DevRuntime(root)
    monkeypatch.setattr(cli_tool, "process_marker", late_marker)
    try:
        assert runtime.up().state == "healthy"
        assert hidden["count"] == 5
        supervisor, _marker = _supervisor(environment_dir(root.resolve()))
        assert identity_matches(supervisor)
    finally:
        runtime.down()
    _ = state_home


def test_unverifiable_supervisor_is_stopped_and_reported(
    tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE})
    runtime = DevRuntime(root)
    original = cli_tool.process_marker

    def missing_marker(pid: int) -> str | None:
        _ = pid
        return None

    monkeypatch.setattr("orchestra.conductor.dev.runtime.IDENTITY_WAIT", 0.3)
    monkeypatch.setattr(cli_tool, "process_marker", missing_marker)
    with pytest.raises(DevError, match="supervisor started without a verified identity"):
        runtime.up()
    monkeypatch.setattr(cli_tool, "process_marker", original)
    metadata = read_metadata(environment_dir(root.resolve()))
    assert metadata is not None
    assert metadata["state"] == "failed"
    assert owned_processes(str(metadata["marker"])) == ()
    _ = state_home


@pytest.mark.parametrize("stop", ["down", "release"])
def test_stopping_during_startup_ends_the_waiting_up(
    tmp_path: Path, state_home: Path, stop: str
) -> None:
    stalled = "import time\nprint('waiting', flush=True)\ntime.sleep(60)\n"
    config = _config().replace('readiness = "http"', 'readiness = { kind = "tcp", timeout = 120 }')
    root = _repo(tmp_path, "repo", config, {"serve.py": stalled})
    runtime = DevRuntime(root)
    env_dir = environment_dir(root.resolve())
    outcome: list[str] = []

    def start() -> None:
        try:
            outcome.append(runtime.up().state)
        except DevError as error:
            outcome.append(str(error))

    worker = threading.Thread(target=start, daemon=True)
    worker.start()
    log = env_dir / "logs" / "web.log"
    deadline = time.time() + 10
    while time.time() < deadline and not (
        log.is_file() and "waiting" in log.read_text(encoding="utf-8")
    ):
        time.sleep(0.05)
    _identity, marker = _supervisor(env_dir)
    stopped = runtime.down() if stop == "down" else runtime.release()
    assert stopped.state == "stopped"
    worker.join(timeout=10)
    assert not worker.is_alive()
    assert outcome == ["the environment was stopped during startup"]
    assert owned_processes(marker) == ()
    recorded = read_metadata(env_dir)
    if stop == "down":
        assert recorded is not None
        assert recorded["state"] == "stopped"
        assert recorded["error"] == ""
    else:
        assert recorded is None
    assert runtime.status().state == "stopped"
    _ = state_home


def test_released_environment_is_free_for_the_next_owner(tmp_path: Path, state_home: Path) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE})
    first = DevRuntime(root, owner="job:build-a")
    first.up()
    with pytest.raises(DevError, match="owned by another job"):
        DevRuntime(root, owner="job:fix-a").up()
    assert first.release().state == "stopped"
    second = DevRuntime(root, owner="job:fix-a")
    assert second.up().owner == "job:fix-a"
    second.release()
    human = DevRuntime(root)
    try:
        status = human.up()
        assert status.owner == "human"
        DevRuntime(root, owner="job:repair-a").release()
        assert _fetch(status.preview_url) == b"web"
    finally:
        human.down()
    _ = state_home


def test_doctor_reports_missing_process_ownership_support(
    tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE})
    runtime = DevRuntime(root)
    assert cli_tool.process_ownership_supported()
    assert runtime.doctor().ok
    monkeypatch.setattr(cli_tool, "_process_stat", lambda pid: None)
    report = runtime.doctor()
    assert not report.ok
    checks = {name: (ok, detail) for name, ok, detail in report.checks}
    ok, detail = checks["process-ownership"]
    assert not ok
    assert "/proc" in detail
    with pytest.raises(DevError, match="/proc"):
        runtime.up()
    _ = state_home


def test_supervisor_runs_the_parent_code_and_ignores_worktree_modules(
    tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE})
    marker = tmp_path / "hijacked"
    hijack = (
        f"from pathlib import Path\nPath({str(marker)!r}).write_text('x')\nraise SystemExit(9)\n"
    )
    package = root / "orchestra" / "conductor" / "dev"
    package.mkdir(parents=True)
    for directory in (root / "orchestra", root / "orchestra" / "conductor", package):
        (directory / "__init__.py").write_text(hijack, encoding="utf-8")
    (package / "supervisor.py").write_text(hijack, encoding="utf-8")
    (root / "runpy.py").write_text(hijack, encoding="utf-8")
    (root / "signal.py").write_text(hijack, encoding="utf-8")
    config = _config().replace(
        f'"{sys.executable}", "serve.py"', f'"{sys.executable}", "-I", "serve.py"'
    )
    (root / "orchestra.toml").write_text(config, encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(root))
    runtime = DevRuntime(root, confine=True)
    try:
        assert runtime.up().state == "healthy"
        supervisor, _marker = _supervisor(environment_dir(root.resolve()))
        environ = Path(f"/proc/{supervisor.pid}/environ").read_bytes().split(b"\0")
        code = str(Path(__file__).resolve().parents[2]).encode()
        assert b"ORCHESTRA_PINNED_CODE=" + code in environ
        assert not marker.exists()
    finally:
        runtime.down()
    _ = state_home


def test_supervisor_uses_the_pinned_code(
    tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE})
    pinned = tmp_path / "pinned"
    shutil.copytree(
        Path(__file__).resolve().parents[2] / "orchestra",
        pinned / "orchestra",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    supervisor_module = pinned / "orchestra" / "conductor" / "dev" / "supervisor.py"
    source = supervisor_module.read_text(encoding="utf-8")
    supervisor_module.write_text(
        source.replace(
            'if __name__ == "__main__":',
            'if __name__ == "__main__":\n    print("pinned-supervisor", flush=True)',
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("ORCHESTRA_PINNED_CODE", str(pinned))
    runtime = DevRuntime(root)
    try:
        assert runtime.up().state == "healthy"
        log = environment_dir(root.resolve()) / "logs" / "supervisor.log"
        assert "pinned-supervisor" in log.read_text(encoding="utf-8")
    finally:
        runtime.down()
    _ = state_home


def test_confined_runtime_refuses_supervisor_code_inside_the_worktree(
    tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE})
    monkeypatch.setenv("ORCHESTRA_PINNED_CODE", str(root))
    with pytest.raises(DevError, match="inside a confined worktree"):
        DevRuntime(root, confine=True).up()
    assert not environment_dir(root.resolve()).exists()
    _ = state_home


@pytest.mark.parametrize("name", ["node_modules", "dist", ".vite", ".venv"])
def test_confinement_refuses_a_symlinked_writable_root(
    tmp_path: Path, state_home: Path, name: str
) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE})
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / name).symlink_to(outside)
    with pytest.raises(DevError, match="symlinked sandbox path"):
        DevRuntime(root, confine=True).up()
    assert list(outside.iterdir()) == []
    _ = state_home


def test_confinement_refuses_a_symlinked_parent_of_a_writable_root(
    tmp_path: Path, state_home: Path
) -> None:
    config = _config().replace('cwd = "."', 'cwd = "linked/app"')
    root = _repo(tmp_path, "repo", config, {"serve.py": _SERVE})
    real = root / "real" / "app"
    real.mkdir(parents=True)
    (real / "serve.py").write_text(_SERVE, encoding="utf-8")
    (real / "node_modules").mkdir()
    (root / "linked").symlink_to(root / "real")
    with pytest.raises(DevError, match="symlinked sandbox path"):
        DevRuntime(root, confine=True).up()
    _ = state_home


def test_confinement_refuses_a_symlinked_environment_directory(
    tmp_path: Path, state_home: Path
) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE})
    loaded = load_project_config(root).dev
    assert loaded is not None
    env_dir = environment_dir(root.resolve())
    (env_dir / "data").mkdir(parents=True)
    (env_dir / "tmp").mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (env_dir / "tmp" / "cache").symlink_to(outside)
    with pytest.raises(ConfineError, match="symlinked sandbox path"):
        service_policy(root.resolve(), env_dir, loaded)
    _ = state_home


@pytest.mark.parametrize("confine", [False, True])
def test_command_readiness_receives_the_service_endpoint(
    tmp_path: Path, state_home: Path, confine: bool
) -> None:
    probe = (
        "import os, shutil, sys, urllib.request\n"
        "assert shutil.which('git')\n"
        "assert 'CANON_STORE' not in os.environ\n"
        "port = sys.argv[1]\n"
        "assert os.environ['ORCHESTRA_DEV_PORT'] == port\n"
        "assert os.environ['ORCHESTRA_DEV_URL'] == sys.argv[2]\n"
        "assert urllib.request.urlopen(sys.argv[2], timeout=2).read() == b'web'\n"
    )
    config = _config().replace(
        'readiness = "http"',
        f'readiness = {{ kind = "command", timeout = 10, '
        f'argv = ["{sys.executable}", "probe.py", "{{port}}", "{{url}}"] }}',
    )
    root = _repo(tmp_path, "repo", config, {"serve.py": _SERVE, "probe.py": probe})
    runtime = DevRuntime(root, confine=confine)
    try:
        assert runtime.up().state == "healthy"
    finally:
        runtime.down()
    _ = state_home


def test_hung_command_readiness_reports_the_service(tmp_path: Path, state_home: Path) -> None:
    probe = "import time\nprint('probe-hanging', flush=True)\ntime.sleep(60)\n"
    config = _config().replace(
        'readiness = "http"',
        f'readiness = {{ kind = "command", timeout = 2, argv = ["{sys.executable}", "probe.py"] }}',
    )
    root = _repo(tmp_path, "repo", config, {"serve.py": _SERVE, "probe.py": probe})
    runtime = DevRuntime(root)
    try:
        with pytest.raises(DevError, match="service web readiness timed out") as caught:
            runtime.up()
        assert "probe-hanging" in str(caught.value)
        metadata = read_metadata(environment_dir(root.resolve()))
        assert metadata is not None
        assert metadata["state"] == "failed"
    finally:
        runtime.down()
    _ = state_home


def _stalling_prepare(tmp_path: Path) -> tuple[Path, Path]:
    gate = tmp_path / "stall"
    prepare = (
        "import os, time\n"
        "from pathlib import Path\n"
        f"if Path({str(gate)!r}).exists():\n"
        "    Path(os.environ['ORCHESTRA_DEV_DATA'], 'reset.pid').write_text(str(os.getpid()))\n"
        "    time.sleep(60)\n"
    )
    config = _config() + f'prepare = ["{sys.executable}", "prepare.py"]\n'
    root = _repo(tmp_path, "repo", config, {"serve.py": _SERVE, "prepare.py": prepare})
    return root, gate


def _wait_for_pid(path: Path) -> int:
    deadline = time.time() + 10
    while time.time() < deadline:
        if path.is_file() and path.read_text(encoding="utf-8"):
            return int(path.read_text(encoding="utf-8"))
        time.sleep(0.05)
    raise AssertionError(f"{path} was not written")


@pytest.mark.parametrize("stop", ["down", "release"])
def test_reset_preparation_is_owned_and_cancellable(
    tmp_path: Path, state_home: Path, stop: str
) -> None:
    root, gate = _stalling_prepare(tmp_path)
    runtime = DevRuntime(root)
    runtime.up()
    env_dir = environment_dir(root.resolve())
    _identity, marker = _supervisor(env_dir)
    gate.write_text("stall", encoding="utf-8")
    outcome: list[str] = []

    def reset() -> None:
        try:
            outcome.append(runtime.reset().state)
        except DevError as error:
            outcome.append(str(error))

    worker = threading.Thread(target=reset, daemon=True)
    worker.start()
    pid = _wait_for_pid(env_dir / "data" / "reset.pid")
    assert identify_process(pid, f"{marker}:@reset:web") is not None
    assert runtime.status().state == "healthy"
    stopped = runtime.down() if stop == "down" else runtime.release()
    assert stopped.state == "stopped"
    worker.join(timeout=10)
    assert not worker.is_alive()
    assert outcome == ["reset was cancelled"]
    assert owned_processes(marker) == ()
    assert runtime.status().state == "stopped"
    _ = state_home


def test_recovery_stops_reset_preparation_left_by_a_crashed_owner(
    tmp_path: Path, state_home: Path
) -> None:
    root, gate = _stalling_prepare(tmp_path)
    owner = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "from pathlib import Path\n"
            "from orchestra.conductor.dev import DevRuntime\n"
            f"runtime = DevRuntime(Path({str(root)!r}), owner='job:a')\n"
            "runtime.up()\n"
            f"Path({str(gate)!r}).write_text('stall')\n"
            "runtime.reset()\n",
        ],
        cwd=Path(__file__).resolve().parents[2],
        env={**os.environ, "XDG_STATE_HOME": str(state_home)},
    )
    env_dir = environment_dir(root.resolve())
    try:
        pid = _wait_for_pid(env_dir / "data" / "reset.pid")
        _identity, marker = _supervisor(env_dir)
        owner.kill()
        owner.wait(timeout=5)
        assert identify_process(pid, f"{marker}:@reset:web") is not None
        assert recover_job_environments() == ()
        assert owned_processes(marker) == ()
        assert read_metadata(env_dir) is None
    finally:
        if owner.poll() is None:
            owner.kill()
            owner.wait(timeout=5)
        recover_job_environments()


def test_recovery_keeps_a_stopped_environment_of_a_live_owner(
    tmp_path: Path, state_home: Path
) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE})
    runtime = DevRuntime(root, owner="job:a")
    runtime.up()
    runtime.down()
    env_dir = environment_dir(root.resolve())
    kept = env_dir / "data" / "kept.txt"
    kept.write_text("kept", encoding="utf-8")
    try:
        assert recover_job_environments() == ()
        assert kept.is_file()
        assert (env_dir / "logs" / "web.log").is_file()
        assert read_metadata(env_dir) is not None
    finally:
        runtime.release()
    _ = state_home


def test_recovery_reports_a_cleanup_error_and_continues(
    tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    roots = [_repo(tmp_path, name, _config(), {"serve.py": _SERVE}) for name in ("one", "two")]
    for root in roots:
        runtime = DevRuntime(root, owner="job:a")
        runtime.up()
        runtime.down()
        env_dir = environment_dir(root.resolve())
        metadata = read_metadata(env_dir)
        assert metadata is not None
        metadata["owner_identity"] = {"pid": os.getpid(), "start_time": -1}
        write_metadata(env_dir, metadata)
    broken = min(roots, key=lambda root: environment_dir(root.resolve()).name)
    original = DevRuntime.release

    def release(self: DevRuntime) -> EnvironmentStatus:
        if self._cwd == broken.resolve():
            raise PermissionError("cannot remove data")
        return original(self)

    monkeypatch.setattr(DevRuntime, "release", release)
    failures = recover_job_environments()
    assert len(failures) == 1
    assert "cannot remove data" in failures[0]
    other = next(root for root in roots if root != broken)
    assert read_metadata(environment_dir(other.resolve())) is None
    _ = state_home


def test_release_removes_read_only_disposable_directories(tmp_path: Path, state_home: Path) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE})
    runtime = DevRuntime(root, owner="job:a")
    runtime.up()
    env_dir = environment_dir(root.resolve())
    locked = env_dir / "data" / "locked"
    locked.mkdir()
    (locked / "file").write_text("x", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("keep", encoding="utf-8")
    (locked / "link").symlink_to(outside)
    locked.chmod(0o500)
    runtime.release()
    assert not locked.exists()
    assert (outside / "keep").is_file()
    _ = state_home


@pytest.mark.parametrize("action", ["down", "release"])
def test_shutdown_leaves_a_later_generation_alone(
    tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE})
    runtime = DevRuntime(root)
    runtime.up()
    env_dir = environment_dir(root.resolve())
    original = DevRuntime._halt
    later: list[EnvironmentStatus] = []

    def halt(self: DevRuntime, path: Path, snapshot: dict[str, object]) -> tuple[str, ...]:
        monkeypatch.setattr(DevRuntime, "_halt", original)
        unresolved = original(self, path, snapshot)  # type: ignore[arg-type]
        later.append(DevRuntime(root).up())
        return unresolved

    monkeypatch.setattr(DevRuntime, "_halt", halt)
    try:
        stopped = runtime.down() if action == "down" else runtime.release()
        assert stopped.state == "stopped"
        recorded = read_metadata(env_dir)
        assert recorded is not None
        assert recorded["state"] == "healthy"
        assert _fetch(later[0].preview_url) == b"web"
    finally:
        runtime.down()
    _ = state_home


@pytest.mark.parametrize("action", ["down", "retire"])
def test_shutdown_does_not_recreate_released_metadata(
    tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE})
    runtime = DevRuntime(root, owner="job:a")
    runtime.up()
    env_dir = environment_dir(root.resolve())
    snapshot = read_metadata(env_dir)
    assert snapshot is not None
    original = DevRuntime._halt

    def halt(self: DevRuntime, path: Path, current: dict[str, object]) -> tuple[str, ...]:
        monkeypatch.setattr(DevRuntime, "_halt", original)
        DevRuntime(root, owner="job:a").release()
        return original(self, path, current)  # type: ignore[arg-type]

    monkeypatch.setattr(DevRuntime, "_halt", halt)
    if action == "down":
        assert runtime.down().state == "stopped"
    else:
        runtime._retire(env_dir, snapshot, state="failed", error="late")
    assert read_metadata(env_dir) is None
    _ = state_home


@pytest.mark.parametrize("swap", ["root-symlink", "parent-symlink", "replacement"])
def test_confinement_refuses_a_root_swapped_after_approval(
    tmp_path: Path, state_home: Path, swap: str
) -> None:
    config = _config().replace('cwd = "."', 'cwd = "web/app"')
    root = _repo(tmp_path, "repo", config, {"serve.py": _SERVE}).resolve()
    app = root / "web" / "app"
    modules = app / "node_modules"
    modules.mkdir(parents=True)
    outside = tmp_path / "outside"
    (outside / "app" / "node_modules").mkdir(parents=True)
    env_dir = environment_dir(root)
    env_dir.mkdir(parents=True)
    loaded = load_project_config(root).dev
    assert loaded is not None
    policy = service_policy(root, env_dir, loaded)
    target = modules / "written"
    command = wrap_service([sys.executable, "-c", f"open({str(target)!r}, 'w').write('x')"], policy)
    allowed = subprocess.run(command, capture_output=True, text=True, check=False)
    assert allowed.returncode == 0, allowed.stderr
    assert target.is_file()
    target.unlink()
    if swap == "root-symlink":
        modules.rmdir()
        modules.symlink_to(outside / "app" / "node_modules")
    elif swap == "parent-symlink":
        shutil.rmtree(root / "web")
        (root / "web").symlink_to(outside)
    else:
        modules.rename(app / "old")
        modules.mkdir()
    refused = subprocess.run(command, capture_output=True, text=True, check=False)
    assert refused.returncode != 0
    assert not target.exists()
    assert list((outside / "app" / "node_modules").iterdir()) == []
    _ = state_home


def test_services_do_not_inherit_the_callers_project_environment(
    tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    serve = (
        "import os\n"
        "assert 'UV_PROJECT_ENVIRONMENT' not in os.environ\n"
        "assert 'VIRTUAL_ENV' not in os.environ\n"
    ) + _SERVE
    root = _repo(tmp_path, "repo", _config(), {"serve.py": serve})
    monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", sys.prefix)
    monkeypatch.setenv("VIRTUAL_ENV", sys.prefix)
    runtime = DevRuntime(root)
    try:
        assert runtime.up().state == "healthy"
    finally:
        runtime.down()
    _ = state_home


def _damage(root: Path, damage: str) -> None:
    config = root / "orchestra.toml"
    if damage == "invalid":
        config.write_text("[dev\n", encoding="utf-8")
    elif damage == "deleted":
        config.unlink()
    else:
        shutil.rmtree(root)


@pytest.mark.parametrize("damage", ["invalid", "deleted", "removed"])
@pytest.mark.parametrize("action", ["down", "release", "recover"])
def test_shutdown_works_from_recorded_state(
    tmp_path: Path, state_home: Path, damage: str, action: str
) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE}).resolve()
    runtime = DevRuntime(root, owner="job:a")
    status = runtime.up()
    env_dir = environment_dir(root)
    _identity, marker = _supervisor(env_dir)
    _damage(root, damage)
    with pytest.raises(DevError, match="owned by another job"):
        DevRuntime(root, owner="job:b").down()
    with pytest.raises(DevError, match="owned by another job"):
        DevRuntime(root, owner="job:b").release()
    assert owned_processes(marker)
    if action == "down":
        assert runtime.down().state == "stopped"
    elif action == "release":
        assert runtime.release().state == "stopped"
        assert read_metadata(env_dir) is None
    else:
        metadata = read_metadata(env_dir)
        assert metadata is not None
        write_metadata(
            env_dir, {**metadata, "owner_identity": {"pid": os.getpid(), "start_time": -1}}
        )
        assert recover_job_environments() == ()
        assert read_metadata(env_dir) is None
    assert owned_processes(marker) == ()
    with pytest.raises(OSError):
        _fetch(status.preview_url)
    _ = state_home


def test_down_from_a_subdirectory_and_beside_a_nested_worktree(
    tmp_path: Path, state_home: Path
) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE}).resolve()
    nested = _repo(root, "nested", _config(), {"serve.py": _SERVE}).resolve()
    (root / "sub").mkdir()
    runtime = DevRuntime(root)
    try:
        status = runtime.up()
        assert DevRuntime(nested).down().state == "stopped"
        assert _fetch(status.preview_url) == b"web"
        assert DevRuntime(root / "sub").down().state == "stopped"
        with pytest.raises(OSError):
            _fetch(status.preview_url)
    finally:
        runtime.down()
    _ = state_home


def test_recovery_refuses_metadata_for_another_worktree(tmp_path: Path, state_home: Path) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE}).resolve()
    other = _repo(tmp_path, "other", _config(), {"serve.py": _SERVE}).resolve()
    runtime = DevRuntime(root, owner="job:a")
    runtime.up()
    env_dir = environment_dir(root)
    metadata = read_metadata(env_dir)
    assert metadata is not None
    try:
        write_metadata(
            env_dir,
            {
                **metadata,
                "worktree": str(other),
                "owner_identity": {"pid": os.getpid(), "start_time": -1},
            },
        )
        failures = recover_job_environments()
        assert len(failures) == 1
        assert "does not match" in failures[0]
        assert owned_processes(str(metadata["marker"]))
    finally:
        write_metadata(env_dir, metadata)
        runtime.release()
    _ = state_home


@pytest.mark.parametrize("ending", ["down", "idle"])
def test_a_job_takes_over_a_stopped_human_environment_with_fresh_data(
    tmp_path: Path, state_home: Path, ending: str
) -> None:
    config = _config(idle=1 if ending == "idle" else 1800)
    root = _repo(tmp_path, "repo", config, {"serve.py": _SERVE}).resolve()
    human = DevRuntime(root)
    loaded = load_project_config(root).dev
    assert loaded is not None
    job = DevRuntime(root, owner="job:a", config=replace(loaded, idle_timeout=1800))
    status = human.up()
    env_dir = environment_dir(root)
    leftover = env_dir / "data" / "human.txt"
    leftover.write_text("human", encoding="utf-8")
    if ending == "down":
        with pytest.raises(DevError, match="owned by another job"):
            job.up()
        assert _fetch(status.preview_url) == b"web"
        human.down()
    else:
        deadline = time.time() + 10
        while time.time() < deadline:
            metadata = read_metadata(env_dir)
            if metadata is not None and metadata.get("state") == "stopped":
                break
            time.sleep(0.05)
    try:
        taken = job.up()
        assert taken.owner == "job:a"
        assert not leftover.exists()
        assert _fetch(taken.preview_url) == b"web"
        with pytest.raises(DevError, match="owned by another job"):
            human.up()
    finally:
        job.release()
    _ = state_home


def test_job_inspection_leaves_a_stopped_human_environment(
    tmp_path: Path, state_home: Path
) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE}).resolve()
    human = DevRuntime(root)
    human.up()
    human.down()
    env_dir = environment_dir(root)
    kept = env_dir / "data" / "human.txt"
    kept.write_text("human", encoding="utf-8")
    job = DevRuntime(root, owner="job:a")
    assert job.status().state == "stopped"
    assert all(chunk.text == "" for chunk in job.logs())
    assert job.down().state == "stopped"
    job.release()
    assert kept.is_file()
    recorded = read_metadata(env_dir)
    assert recorded is not None and recorded["owner"] == "human"
    _ = state_home


def test_confined_preparation_creates_directory_only_ignored_outputs(
    tmp_path: Path, state_home: Path
) -> None:
    prepare = (
        "from pathlib import Path\n"
        "for name in ('node_modules', 'dist'):\n"
        "    Path(name).mkdir(exist_ok=True)\n"
        "    (Path(name) / 'built').write_text('ok')\n"
    )
    config = _config() + f'prepare = ["{sys.executable}", "prepare.py"]\n'
    root = _repo(
        tmp_path,
        "repo",
        config,
        {"serve.py": _SERVE, "prepare.py": prepare, ".gitignore": "node_modules/\ndist/\n"},
    )
    runtime = DevRuntime(root, owner="job:a", confine=True)
    try:
        assert runtime.up().state == "healthy"
        assert (root / "node_modules" / "built").is_file()
        assert (root / "dist" / "built").is_file()
        assert not (root / ".vite").exists()
    finally:
        runtime.release()
    _ = state_home


def test_doctor_resolves_executables_from_the_service_directory(
    tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = (
        '[verify.unit]\nrunner = ["true", "{tests}", "{report}"]\n\n[dev]\n'
        '[dev.services.web]\nargv = ["./bin/serve"]\ncwd = "app"\ndepends_on = []\n'
        'readiness = "http"\n'
        '[dev.services.db]\nargv = ["{cwd}/bin/serve"]\ncwd = "app"\ndepends_on = []\n'
        'readiness = "http"\n'
    )
    root = _repo(tmp_path, "repo", config, {})
    binaries = root / "app" / "bin"
    binaries.mkdir(parents=True)
    (root / "app" / "serve.py").write_text(_SERVE, encoding="utf-8")
    launcher = binaries / "serve"
    launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" serve.py\n', encoding="utf-8")
    launcher.chmod(0o755)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    runtime = DevRuntime(root)
    assert runtime.doctor().ok
    try:
        assert runtime.up().state == "healthy"
    finally:
        runtime.down()
    (elsewhere / "bin").mkdir()
    decoy = elsewhere / "bin" / "serve"
    decoy.write_text("#!/bin/sh\n", encoding="utf-8")
    decoy.chmod(0o755)
    launcher.chmod(0o644)
    report = runtime.doctor()
    checks = {name: ok for name, ok, _detail in report.checks}
    assert not report.ok
    assert not checks["web.argv"]
    assert not checks["db.argv"]
    _ = state_home


def test_doctor_checks_preparation_and_readiness_executables(
    tmp_path: Path, state_home: Path
) -> None:
    config = (
        _config().replace(
            'readiness = "http"',
            'readiness = { kind = "command", argv = ["orchestra-missing-probe"] }',
        )
        + 'prepare = ["./missing-prepare"]\n'
    )
    root = _repo(tmp_path, "repo", config, {"serve.py": _SERVE})
    checks = {name: ok for name, ok, _detail in DevRuntime(root).doctor().checks}
    assert checks["web.argv"]
    assert not checks["web.prepare"]
    assert not checks["web.readiness"]
    _ = state_home


def test_idle_expiry_stops_a_descendant_that_left_its_process_group(
    tmp_path: Path, state_home: Path
) -> None:
    serve = (
        "import os, subprocess, sys\n"
        "from pathlib import Path\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], "
        "start_new_session=True)\n"
        "Path(os.environ['ORCHESTRA_DEV_DATA'], 'child.pid').write_text(str(child.pid))\n"
    ) + _SERVE
    root = _repo(tmp_path, "repo", _config(idle=1), {"serve.py": serve}).resolve()
    runtime = DevRuntime(root)
    runtime.up()
    env_dir = environment_dir(root)
    child = _wait_for_pid(env_dir / "data" / "child.pid")
    deadline = time.time() + 10
    while time.time() < deadline and cli_tool.process_alive(child):
        time.sleep(0.05)
    assert not cli_tool.process_alive(child)
    runtime.down()
    _ = state_home


def _owner_process(root: Path, state_home: Path, body: str) -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        [
            sys.executable,
            "-c",
            "from pathlib import Path\n"
            "from orchestra.conductor.dev import DevRuntime\n"
            f"runtime = DevRuntime(Path({str(root)!r}))\n" + body,
        ],
        cwd=Path(__file__).resolve().parents[2],
        env={**os.environ, "XDG_STATE_HOME": str(state_home)},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _assert_job_takes_over(root: Path) -> None:
    job = DevRuntime(root, owner="job:a")
    try:
        assert job.status().state == "stopped"
        assert job.up().owner == "job:a"
    finally:
        job.release()


def test_interrupted_human_reset_does_not_block_a_job(
    tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, gate = _stalling_prepare(tmp_path)
    human = DevRuntime(root)
    human.up()
    human.down()
    env_dir = environment_dir(root.resolve())
    gate.write_text("stall", encoding="utf-8")
    original = DevRuntime._reset_metadata

    def interrupt(self: DevRuntime, path: Path, generation: str, token: str) -> object:
        if (env_dir / "data" / "reset.pid").is_file():
            raise KeyboardInterrupt
        return original(self, path, generation, token)

    monkeypatch.setattr(DevRuntime, "_reset_metadata", interrupt)
    with pytest.raises(KeyboardInterrupt):
        human.reset()
    monkeypatch.setattr(DevRuntime, "_reset_metadata", original)
    recorded = read_metadata(env_dir)
    assert recorded is not None
    assert "reset" not in recorded and "reset_owner" not in recorded
    assert owned_processes(str(recorded["marker"])) == ()
    gate.unlink()
    _assert_job_takes_over(root)
    _ = state_home


def test_unstartable_reset_preparation_does_not_block_a_job(
    tmp_path: Path, state_home: Path
) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE}).resolve()
    human = DevRuntime(root)
    human.up()
    human.down()
    (root / "orchestra.toml").write_text(
        _config() + 'prepare = ["./missing-prepare"]\n', encoding="utf-8"
    )
    with pytest.raises(DevError, match="service web preparation failed"):
        human.reset()
    recorded = read_metadata(environment_dir(root))
    assert recorded is not None and "reset" not in recorded
    (root / "orchestra.toml").write_text(_config(), encoding="utf-8")
    _assert_job_takes_over(root)
    _ = state_home


def test_active_human_reset_is_protected_until_its_owner_crashes(
    tmp_path: Path, state_home: Path
) -> None:
    root, gate = _stalling_prepare(tmp_path)
    human = DevRuntime(root)
    human.up()
    human.down()
    gate.write_text("stall", encoding="utf-8")
    env_dir = environment_dir(root.resolve())
    owner = _owner_process(root, state_home, "runtime.reset()\n")
    job = DevRuntime(root, owner="job:a")
    try:
        pid = _wait_for_pid(env_dir / "data" / "reset.pid")
        for operation in (job.up, job.status, job.reset, job.down):
            with pytest.raises(DevError, match="owned by another job"):
                operation()
        with pytest.raises(DevError, match="another reset is in progress"):
            human.reset()
        assert cli_tool.process_alive(pid)
        owner.kill()
        owner.wait(timeout=5)
        assert cli_tool.process_alive(pid)
        gate.unlink()
        assert job.up().owner == "job:a"
        assert not cli_tool.process_alive(pid)
    finally:
        if owner.poll() is None:
            owner.kill()
            owner.wait(timeout=5)
        job.release()


def test_human_startup_is_protected_while_active_and_reclaimed_once_abandoned(
    tmp_path: Path, state_home: Path
) -> None:
    stalled = (
        "import os, time\n"
        "from pathlib import Path\n"
        f"if Path({str(tmp_path / 'stall')!r}).exists():\n"
        "    Path(os.environ['ORCHESTRA_DEV_DATA'], 'stalled.pid').write_text(str(os.getpid()))\n"
        "    time.sleep(60)\n"
    ) + _SERVE
    config = _config().replace('readiness = "http"', 'readiness = { kind = "http", timeout = 120 }')
    root = _repo(tmp_path, "repo", config, {"serve.py": stalled}).resolve()
    gate = tmp_path / "stall"
    gate.write_text("stall", encoding="utf-8")
    env_dir = environment_dir(root)
    owner = _owner_process(root, state_home, "runtime.up()\n")
    job = DevRuntime(root, owner="job:a")
    try:
        service = _wait_for_pid(env_dir / "data" / "stalled.pid")
        supervisor, marker = _supervisor(env_dir)
        with pytest.raises(DevError, match="owned by another job"):
            job.up()
        os.kill(supervisor.pid, signal.SIGSTOP)
        owner.kill()
        owner.wait(timeout=5)
        with pytest.raises(DevError, match="owned by another job"):
            job.up()
        os.kill(supervisor.pid, signal.SIGKILL)
        deadline = time.time() + 5
        while time.time() < deadline and identity_matches(supervisor):
            time.sleep(0.05)
        recorded = read_metadata(env_dir)
        assert recorded is not None and recorded["state"] == "starting"
        assert cli_tool.process_alive(service)
        gate.unlink()
        assert job.up().owner == "job:a"
        assert owned_processes(marker) == ()
    finally:
        if owner.poll() is None:
            owner.kill()
            owner.wait(timeout=5)
        job.release()


@pytest.mark.parametrize("operation", ["up", "reset", "down"])
def test_job_cannot_take_over_during_a_human_operation_window(
    tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE}).resolve()
    human = DevRuntime(root)
    job = DevRuntime(root, owner="job:a")
    human.up()
    if operation == "up":
        env_dir = environment_dir(root)
        supervisor, _marker = _supervisor(env_dir)
        os.kill(supervisor.pid, signal.SIGKILL)
        deadline = time.time() + 5
        while time.time() < deadline and identity_matches(supervisor):
            time.sleep(0.05)
        metadata = read_metadata(env_dir)
        assert metadata is not None
        write_metadata(env_dir, {**metadata, "state": "failed"})
    original = DevRuntime._retire
    refusals: list[str] = []

    def retire(
        self: DevRuntime, path: Path, snapshot: dict[str, object], **kwargs: str
    ) -> EnvironmentStatus:
        monkeypatch.setattr(DevRuntime, "_retire", original)
        stopped = original(self, path, snapshot, **kwargs)  # type: ignore[arg-type]
        try:
            job.up()
        except DevError as error:
            refusals.append(str(error))
        return stopped

    monkeypatch.setattr(DevRuntime, "_retire", retire)
    try:
        getattr(human, operation)()
        assert refusals == ["refusing to control an environment owned by another job"]
        recorded = read_metadata(environment_dir(root))
        assert recorded is not None and recorded["owner"] == "human"
    finally:
        human.down()
    _assert_job_takes_over(root)
    _ = state_home


def test_concurrent_human_and_job_starts_leave_one_owner(tmp_path: Path, state_home: Path) -> None:
    root = _repo(tmp_path, "repo", _config(), {"serve.py": _SERVE}).resolve()
    human = DevRuntime(root)
    job = DevRuntime(root, owner="job:a")
    human.up()
    human.down()
    barrier = threading.Barrier(2)

    def start(runtime: DevRuntime) -> str:
        barrier.wait(timeout=10)
        try:
            return runtime.up().owner
        except DevError as error:
            assert "owned by another job" in str(error)
            return ""

    with ThreadPoolExecutor(max_workers=2) as pool:
        owners = [owner for owner in pool.map(start, (human, job)) if owner]
    recorded = read_metadata(environment_dir(root))
    assert recorded is not None
    winner = str(recorded["owner"])
    assert winner in owners
    DevRuntime(root, owner=winner).release()
    _ = state_home


def test_down_before_the_first_up_reports_the_configured_seed(
    tmp_path: Path, state_home: Path
) -> None:
    root = _repo(tmp_path, "repo", _config(extra='seed = "custom"\n'), {"serve.py": _SERVE})
    runtime = DevRuntime(root)
    assert runtime.down().seed == "custom"
    assert runtime.status().seed == "custom"
    runtime.up()
    runtime.release()
    assert runtime.down().seed == "custom"
    (root / "orchestra.toml").write_text("[dev\n", encoding="utf-8")
    assert runtime.down().seed == "default"
    _ = state_home


def test_doctor_marks_executables_that_preparation_may_provide(
    tmp_path: Path, state_home: Path
) -> None:
    build = (
        "import os\n"
        "from pathlib import Path\n"
        "target = Path('built/serve')\n"
        "target.parent.mkdir(exist_ok=True)\n"
        f"target.write_text('#!/bin/sh\\nexec \"{sys.executable}\" serve.py\\n')\n"
        "os.chmod(target, 0o755)\n"
    )
    config = (
        _config()
        .replace(f'["{sys.executable}", "serve.py"]', '["./built/serve"]')
        .replace('readiness = "http"', 'readiness = { kind = "command", argv = ["./built/probe"] }')
        + f'prepare = ["{sys.executable}", "build.py"]\n'
    )
    build += "probe = Path('built/probe')\nprobe.write_text('#!/bin/sh\\nexit 0\\n')\nos.chmod(probe, 0o755)\n"
    root = _repo(tmp_path, "repo", config, {"serve.py": _SERVE, "build.py": build})
    runtime = DevRuntime(root)
    report = runtime.doctor()
    checks = {name: (ok, detail) for name, ok, detail in report.checks}
    assert report.ok
    for name in ("web.argv", "web.readiness"):
        ok, detail = checks[name]
        assert ok and detail.startswith("unverified:")
    assert not (root / "built").exists()
    try:
        assert runtime.up().state == "healthy"
    finally:
        runtime.down()
    checks = {name: (ok, detail) for name, ok, detail in runtime.doctor().checks}
    assert checks["web.argv"][0] and not checks["web.argv"][1].startswith("unverified:")
    (root / "built" / "serve").chmod(0o644)
    assert not runtime.doctor().ok
    _ = state_home
