from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from orchestra.conductor.dev.paths import environment_dir
from orchestra.conductor.dev.recover import recover_job_environments
from orchestra.conductor.dev.runtime import DevRuntime
from orchestra.conductor.dev.store import (
    metadata_lock,
    parse_identity,
    read_metadata,
    write_metadata,
)
from orchestra.stage.deliver.dev_session import JobDevSession
from orchestra.tools.cli_tool import (
    ProcessIdentity,
    identify_process,
    identity_matches,
    owned_processes,
    process_start_time,
)
from orchestra.tools.sandbox import probe_sandbox

_SERVE = """\
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DATA = Path(os.environ["ORCHESTRA_DEV_DATA"])
DATA.mkdir(parents=True, exist_ok=True)
marker = DATA / "value.txt"
if not marker.exists():
    marker.write_text(os.environ.get("ORCHESTRA_DEV_SEED", "demo"))

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(marker.read_text().encode())

    def log_message(self, format, *args):
        pass

ThreadingHTTPServer(
    (os.environ["ORCHESTRA_DEV_HOST"], int(os.environ["ORCHESTRA_DEV_PORT"])),
    Handler,
).serve_forever()
"""


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True)


def _repo(tmp_path: Path, name: str) -> Path:
    root = tmp_path / name
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "test")
    (root / "serve.py").write_text(_SERVE, encoding="utf-8")
    (root / "orchestra.toml").write_text(
        "[verify.unit]\n"
        'runner = ["true", "{tests}", "{report}"]\n\n'
        "[dev]\n"
        'seed = "demo"\n'
        'preview = "web"\n\n'
        "[dev.services.web]\n"
        f'argv = ["{sys.executable}", "serve.py"]\n'
        'cwd = "."\n'
        "depends_on = []\n"
        'readiness = "http"\n',
        encoding="utf-8",
    )
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "init")
    return root


@pytest.fixture
def state_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    state = tmp_path / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    monkeypatch.delenv("ORCHESTRA_PINNED_CODE", raising=False)
    return state


def _require_sandbox() -> None:
    probe = probe_sandbox()
    if not probe.available:
        raise AssertionError(probe.reason or "OS sandbox is unavailable")


def _open(session: JobDevSession) -> None:
    session.open()
    peers = session.peers
    if peers is not None:
        with peers.launching() as bind:
            bind(os.getpid())


def _client(session: JobDevSession, *args: str) -> dict[str, object]:
    completed = subprocess.run(
        [session.environment()["ORCHESTRA_DEV_CLIENT"], *args],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    loaded = json.loads(completed.stdout)
    assert isinstance(loaded, dict)
    return loaded


def _start_together(
    first: JobDevSession, second: JobDevSession
) -> tuple[dict[str, object], dict[str, object]]:
    barrier = threading.Barrier(2)

    def start(session: JobDevSession) -> dict[str, object]:
        barrier.wait(timeout=10)
        return _client(session, "up")

    with ThreadPoolExecutor(max_workers=2) as pool:
        one, two = pool.map(start, (first, second))
    return one, two


def _disposable(tree: Path) -> tuple[Path, Path]:
    env_dir = environment_dir(tree.resolve())
    data = env_dir / "data" / "value.txt"
    scratch = env_dir / "tmp" / "scratch.txt"
    assert data.is_file()
    scratch.write_text("scratch", encoding="utf-8")
    return data, scratch


def _assert_released(tree: Path, disposable: tuple[Path, Path]) -> None:
    env_dir = environment_dir(tree.resolve())
    for path in disposable:
        assert not path.exists()
    assert list((env_dir / "data").iterdir()) == []
    assert list((env_dir / "tmp").iterdir()) == []
    assert read_metadata(env_dir) is None


def _fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=2) as response:
        return response.read()


def test_two_edit_jobs_keep_independent_previews(tmp_path: Path, state_home: Path) -> None:
    _require_sandbox()
    first_tree = _repo(tmp_path, "one")
    second_tree = _repo(tmp_path, "two")
    live = tmp_path / "live-store"
    live.mkdir()
    sentinel = live / "canon.db"
    sentinel.write_text("live\n", encoding="utf-8")
    first = JobDevSession(
        "job-a", (first_tree,), tools="edit", trusted_base="HEAD", require_confine=True
    )
    second = JobDevSession(
        "job-b", (second_tree,), tools="edit", trusted_base="HEAD", require_confine=True
    )
    _open(first)
    _open(second)
    try:
        one, two = _start_together(first, second)
        url_one = str(one["result"]["preview_url"])  # type: ignore[index]
        url_two = str(two["result"]["preview_url"])  # type: ignore[index]
        assert url_one != url_two
        assert _fetch(url_one) == b"demo"
        assert _fetch(url_two) == b"demo"
        data_one = environment_dir(first_tree.resolve()) / "data" / "value.txt"
        data_one.write_text("mutated", encoding="utf-8")
        reset = _client(first, "reset")
        assert _fetch(str(reset["result"]["preview_url"])) == b"demo"  # type: ignore[index]
        assert _fetch(url_two) == b"demo"
        sibling = environment_dir(second_tree.resolve()) / "data" / "value.txt"
        assert sibling.read_text(encoding="utf-8") == "demo"
        assert sentinel.read_text(encoding="utf-8") == "live\n"
        disposable = _disposable(first_tree)
        failures = first.close()
        assert failures == ()
        _assert_released(first_tree, disposable)
        with pytest.raises(OSError):
            _fetch(url_one)
        assert _fetch(url_two) == b"demo"
        assert sibling.is_file()
    finally:
        first.close()
        second.close()
    _ = state_home


def test_cancelling_one_owner_leaves_the_sibling_preview(tmp_path: Path, state_home: Path) -> None:
    _require_sandbox()
    first_tree = _repo(tmp_path, "one")
    second_tree = _repo(tmp_path, "two")
    first = JobDevSession(
        "job-a", (first_tree,), tools="edit", trusted_base="HEAD", require_confine=True
    )
    second = JobDevSession(
        "job-b", (second_tree,), tools="edit", trusted_base="HEAD", require_confine=True
    )
    _open(first)
    _open(second)
    try:
        one, two = _start_together(first, second)
        url_one = str(one["result"]["preview_url"])  # type: ignore[index]
        url_two = str(two["result"]["preview_url"])  # type: ignore[index]
        disposable = _disposable(first_tree)
        cancelled = threading.Event()

        def cancel() -> None:
            first.close()
            cancelled.set()

        worker = threading.Thread(target=cancel)
        worker.start()
        worker.join(timeout=10)
        assert cancelled.is_set()
        _assert_released(first_tree, disposable)
        with pytest.raises(OSError):
            _fetch(url_one)
        assert _fetch(url_two) == b"demo"
        assert _client(second, "status")["result"]["state"] == "healthy"  # type: ignore[index]
    finally:
        first.close()
        second.close()
    _ = state_home


def test_timeout_releases_only_the_finished_job(tmp_path: Path, state_home: Path) -> None:
    _require_sandbox()
    first_tree = _repo(tmp_path, "one")
    second_tree = _repo(tmp_path, "two")
    first = JobDevSession(
        "job-a", (first_tree,), tools="edit", trusted_base="HEAD", require_confine=True
    )
    second = JobDevSession(
        "job-b", (second_tree,), tools="edit", trusted_base="HEAD", require_confine=True
    )
    _open(first)
    _open(second)
    try:
        one, two = _start_together(first, second)
        url_two = str(two["result"]["preview_url"])  # type: ignore[index]
        disposable = _disposable(first_tree)
        time.sleep(0.1)
        assert first.close() == ()
        _assert_released(first_tree, disposable)
        with pytest.raises(OSError):
            _fetch(str(one["result"]["preview_url"]))  # type: ignore[index]
        assert _fetch(url_two) == b"demo"
    finally:
        first.close()
        second.close()
    _ = state_home


def test_crashed_owner_leaves_recoverable_state(tmp_path: Path, state_home: Path) -> None:
    _require_sandbox()
    tree = _repo(tmp_path, "one")
    ready = tmp_path / "ready.json"
    owner = tmp_path / "owner.py"
    owner.write_text(
        "\n".join(
            [
                "import json, time",
                "from pathlib import Path",
                "from orchestra.stage.deliver.dev_session import JobDevSession",
                f"tree = Path({str(tree)!r})",
                f"ready = Path({str(ready)!r})",
                "session = JobDevSession(",
                '    "job-a", (tree,), tools="edit", trusted_base="HEAD", require_confine=True',
                ")",
                "session.open()",
                "import os",
                "with session.peers.launching() as bind:",
                "    bind(os.getpid())",
                "client = session.environment()['ORCHESTRA_DEV_CLIENT']",
                "import subprocess",
                "started = subprocess.run([client, 'up'], check=True, capture_output=True, text=True)",
                "payload = json.loads(started.stdout)",
                "ready.write_text(json.dumps(payload), encoding='utf-8')",
                "time.sleep(60)",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    parent = subprocess.Popen(
        [sys.executable, str(owner)],
        cwd=Path(__file__).resolve().parents[2],
        env={**os.environ, "XDG_STATE_HOME": str(state_home)},
    )
    try:
        deadline = time.time() + 20
        while time.time() < deadline and not ready.is_file():
            if parent.poll() is not None:
                raise AssertionError("owner process exited before the preview started")
            time.sleep(0.05)
        assert ready.is_file()
        started = json.loads(ready.read_text(encoding="utf-8"))
        url = str(started["result"]["preview_url"])
        metadata = read_metadata(environment_dir(tree.resolve()))
        assert metadata is not None
        supervisor = metadata.get("supervisor")
        assert isinstance(supervisor, dict)
        pid = supervisor["pid"]
        assert type(pid) is int
        parent.kill()
        parent.wait(timeout=5)
        time.sleep(0.2)
        assert Path(f"/proc/{pid}").exists()
        disposable = _disposable(tree)
        failures = recover_job_environments()
        assert failures == ()
        _assert_released(tree, disposable)
        recovered = DevRuntime(tree, owner="job:job-a", confine=True).status()
        assert recovered.state in {"stopped", "failed"}
        with pytest.raises(OSError):
            _fetch(url)
        assert not Path(f"/proc/{pid}").exists()
    finally:
        if parent.poll() is None:
            parent.kill()
            parent.wait(timeout=5)
        recover_job_environments()
    _ = state_home


def test_live_owner_preview_is_not_recovered(tmp_path: Path, state_home: Path) -> None:
    _require_sandbox()
    tree = _repo(tmp_path, "one")
    session = JobDevSession(
        "job-a", (tree,), tools="edit", trusted_base="HEAD", require_confine=True
    )
    _open(session)
    try:
        started = _client(session, "up")
        url = str(started["result"]["preview_url"])  # type: ignore[index]
        assert recover_job_environments() == ()
        assert _fetch(url) == b"demo"
    finally:
        session.close()
    _ = state_home


def _replace_supervisor(env_dir: Path, pid: int, offset: int) -> tuple[ProcessIdentity, str]:
    start = process_start_time(pid)
    assert start is not None
    with metadata_lock(env_dir):
        metadata = read_metadata(env_dir)
        assert metadata is not None
        original = parse_identity(metadata.get("supervisor"))
        assert original is not None and identity_matches(original)
        metadata["supervisor"] = {
            "pid": pid,
            "start_time": start + offset,
            "marker": "stale-marker",
            "pgid": pid,
        }
        write_metadata(env_dir, metadata)
    return original, str(metadata["marker"])


def test_cleanup_failure_does_not_stop_the_sibling(tmp_path: Path, state_home: Path) -> None:
    _require_sandbox()
    first_tree = _repo(tmp_path, "one")
    second_tree = _repo(tmp_path, "two")
    first = JobDevSession(
        "job-a", (first_tree,), tools="edit", trusted_base="HEAD", require_confine=True
    )
    second = JobDevSession(
        "job-b", (second_tree,), tools="edit", trusted_base="HEAD", require_confine=True
    )
    _open(first)
    _open(second)
    victim = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        one, two = _start_together(first, second)
        url_one = str(one["result"]["preview_url"])  # type: ignore[index]
        url_two = str(two["result"]["preview_url"])  # type: ignore[index]
        env_dir = environment_dir(first_tree.resolve())
        original, marker = _replace_supervisor(env_dir, victim.pid, 0)
        failures = first.close()
        assert len(failures) == 1
        assert f"unresolved cleanup: supervisor pid {victim.pid}" in failures[0]
        assert victim.poll() is None
        assert identify_process(victim.pid, "stale-marker") is None
        assert not identity_matches(original)
        assert owned_processes(marker) == ()
        with pytest.raises(OSError):
            _fetch(url_one)
        recorded = read_metadata(env_dir)
        assert recorded is not None
        assert recorded["state"] == "failed"
        assert recorded["unresolved"]
        assert first.close()
        assert victim.poll() is None
        assert _fetch(url_two) == b"demo"
        assert _client(second, "status")["result"]["state"] == "healthy"  # type: ignore[index]
    finally:
        victim.kill()
        victim.wait(timeout=5)
        first.close()
        second.close()
    _ = state_home


def test_stale_supervisor_identity_does_not_leak_processes(
    tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _require_sandbox()
    monkeypatch.setattr("orchestra.conductor.dev.runtime._STOP_WAIT", 1.0)
    first_tree = _repo(tmp_path, "one")
    second_tree = _repo(tmp_path, "two")
    first = JobDevSession(
        "job-a", (first_tree,), tools="edit", trusted_base="HEAD", require_confine=True
    )
    second = JobDevSession(
        "job-b", (second_tree,), tools="edit", trusted_base="HEAD", require_confine=True
    )
    _open(first)
    _open(second)
    victim = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        one, two = _start_together(first, second)
        url_one = str(one["result"]["preview_url"])  # type: ignore[index]
        url_two = str(two["result"]["preview_url"])  # type: ignore[index]
        env_dir = environment_dir(first_tree.resolve())
        original, marker = _replace_supervisor(env_dir, victim.pid, 99)
        os.kill(original.pid, signal.SIGSTOP)
        assert first.close() == ()
        assert not identity_matches(original)
        assert owned_processes(marker) == ()
        with pytest.raises(OSError):
            _fetch(url_one)
        assert victim.poll() is None
        assert _fetch(url_two) == b"demo"
    finally:
        victim.kill()
        victim.wait(timeout=5)
        first.close()
        second.close()
    _ = state_home


def test_independent_check_command_still_runs_after_cleanup(
    tmp_path: Path, state_home: Path
) -> None:
    _require_sandbox()
    tree = _repo(tmp_path, "one")
    session = JobDevSession(
        "job-a", (tree,), tools="edit", trusted_base="HEAD", require_confine=True
    )
    _open(session)
    _client(session, "up")
    assert session.close() == ()
    checked = subprocess.run(
        [sys.executable, "-c", "print('check-ok')"],
        check=False,
        capture_output=True,
        text=True,
        cwd=tree,
    )
    assert checked.returncode == 0
    assert checked.stdout.strip() == "check-ok"
    _ = state_home


def test_next_job_and_human_reuse_a_released_worktree(tmp_path: Path, state_home: Path) -> None:
    _require_sandbox()
    tree = _repo(tmp_path, "one")
    for job in ("build-a", "fix-a"):
        session = JobDevSession(
            job, (tree,), tools="edit", trusted_base="HEAD", require_confine=True
        )
        _open(session)
        try:
            started = _client(session, "up")
            assert started["result"]["owner"] == f"job:{job}"  # type: ignore[index]
            assert _fetch(str(started["result"]["preview_url"])) == b"demo"  # type: ignore[index]
            disposable = _disposable(tree)
        finally:
            failures = session.close()
        assert failures == ()
        _assert_released(tree, disposable)
    human = DevRuntime(tree)
    try:
        status = human.up()
        assert status.owner == "human"
        assert _fetch(status.preview_url) == b"demo"
    finally:
        human.down()
    _ = state_home


def test_closing_a_job_during_startup_ends_the_pending_up(tmp_path: Path, state_home: Path) -> None:
    _require_sandbox()
    tree = _repo(tmp_path, "one")
    (tree / "serve.py").write_text(
        "import time\nprint('waiting', flush=True)\ntime.sleep(60)\n", encoding="utf-8"
    )
    session = JobDevSession(
        "job-a", (tree,), tools="edit", trusted_base="HEAD", require_confine=True
    )
    _open(session)
    client = session.environment()["ORCHESTRA_DEV_CLIENT"]
    pending = subprocess.Popen(
        [client, "up"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    try:
        env_dir = environment_dir(tree.resolve())
        log = env_dir / "logs" / "web.log"
        deadline = time.time() + 10
        while time.time() < deadline and not (
            log.is_file() and "waiting" in log.read_text(encoding="utf-8")
        ):
            time.sleep(0.05)
        metadata = read_metadata(env_dir)
        assert metadata is not None
        marker = str(metadata["marker"])
        assert session.close() == ()
        stdout, stderr = pending.communicate(timeout=10)
        assert pending.returncode == 1, stdout + stderr
        assert "stopped during startup" in json.loads(stdout)["error"]
        assert owned_processes(marker) == ()
        assert read_metadata(env_dir) is None
    finally:
        if pending.poll() is None:
            pending.kill()
            pending.wait(timeout=5)
        session.close()
    _ = state_home
