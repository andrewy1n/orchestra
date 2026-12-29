from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from orchestra.conductor.dev import DevError, DevRuntime, EnvironmentStatus
from orchestra.conductor.dev.paths import environment_dir
from orchestra.conductor.dev.store import (
    metadata_lock,
    parse_identity,
    read_metadata,
    write_metadata,
)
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
