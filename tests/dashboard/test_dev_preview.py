from __future__ import annotations

import http.client
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from dashboard.dev.prepare import LOCK_STAMP
from orchestra.conductor.dev import DevError, DevRuntime
from orchestra.conductor.dev.paths import environment_dir
from orchestra.conductor.dev.store import DATA_DIR, read_metadata
from orchestra.conductor.dev.types import EnvironmentStatus, ServiceStatus
from orchestra.stage.deliver.dev_session import JobDevSession
from orchestra.tools.cli_tool import owned_processes, process_alive, process_marker
from orchestra.tools.git import Git
from orchestra.tools.sandbox import probe_sandbox

REPO = Path(__file__).resolve().parents[2]
_SKIP = {".git", ".venv", "node_modules", "dist", ".tmp-dev", "__pycache__", ".suite"}


def _fetch(url: str, timeout: float = 5.0) -> tuple[int, bytes]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def _json(url: str) -> object:
    status, body = _fetch(url)
    assert status == 200, body
    return json.loads(body.decode())


def _service(status: EnvironmentStatus, name: str) -> ServiceStatus:
    return next(item for item in status.services if item.name == name)


@pytest.fixture
def state_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    state = tmp_path / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    monkeypatch.delenv("ORCHESTRA_PINNED_CODE", raising=False)
    monkeypatch.delenv("ORCHESTRA_STORE", raising=False)
    monkeypatch.delenv("CANON_STORE", raising=False)
    monkeypatch.delenv("DASHBOARD_API_TARGET", raising=False)
    for key in ("UV_PROJECT_ENVIRONMENT", "VIRTUAL_ENV", "PYTHONPATH", "UV_NO_SYNC"):
        monkeypatch.delenv(key, raising=False)
    return state


def _sibling(tree: Path) -> Path:
    tree.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(REPO, tree, ignore=shutil.ignore_patterns(*_SKIP), symlinks=True)
    git = Git(tree)
    git.text("init", "-q")
    git.text("config", "user.email", "test@example.com")
    git.text("config", "user.name", "test")
    git.text("add", "-A")
    git.text("commit", "-qm", "sibling")
    frontend = tree / "dashboard" / "frontend"
    source_modules = REPO / "dashboard" / "frontend" / "node_modules"
    if source_modules.is_dir() and not (frontend / "node_modules").exists():
        (frontend / "node_modules").symlink_to(source_modules)
    return tree


def test_two_previews_proxy_to_their_own_api(
    tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DASHBOARD_API_TARGET", "http://127.0.0.1:9")
    monkeypatch.setenv("ORCHESTRA_DEV_SERVICE_API_URL", "http://127.0.0.1:9/")
    primary = _sibling(tmp_path / "one")
    sibling = _sibling(tmp_path / "two")
    first = DevRuntime(primary)
    second = DevRuntime(sibling)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            one, two = pool.map(DevRuntime.up, (first, second))
        assert one.preview_url != two.preview_url
        api_one = _service(one, "api")
        api_two = _service(two, "api")
        assert api_one.url != api_two.url
        snap_one = _json(one.preview_url.rstrip("/") + "/api/snapshot")
        snap_two = _json(two.preview_url.rstrip("/") + "/api/snapshot")
        assert isinstance(snap_one, dict) and isinstance(snap_two, dict)
        efforts_one = {row["effort"] for row in snap_one["efforts"]}
        efforts_two = {row["effort"] for row in snap_two["efforts"]}
        assert "e2e-alpha" in efforts_one
        assert "e2e-alpha" in efforts_two
        token_one = _fetch(api_one.url.rstrip("/") + "/api/token")
        token_two = _fetch(api_two.url.rstrip("/") + "/api/token")
        assert token_one[0] == 200
        assert token_two[0] == 200
        assert token_one[1] != b""
    finally:
        first.down()
        second.down()
    _ = state_home


def test_reset_recreates_only_the_selected_seed(tmp_path: Path, state_home: Path) -> None:
    primary = _sibling(tmp_path / "one")
    sibling = _sibling(tmp_path / "two")
    first = DevRuntime(primary)
    second = DevRuntime(sibling)
    try:
        first.up()
        two = second.up()
        data_one = environment_dir(primary.resolve()) / DATA_DIR / "project"
        marker = data_one / "preview-mutation.txt"
        marker.write_text("changed", encoding="utf-8")
        sibling_marker = (
            environment_dir(sibling.resolve()) / DATA_DIR / "project" / "preview-mutation.txt"
        )
        assert not sibling_marker.exists()
        reset = first.reset()
        assert reset.state == "healthy"
        assert not marker.exists()
        snap_two = _json(two.preview_url.rstrip("/") + "/api/snapshot")
        assert isinstance(snap_two, dict)
        assert "e2e-alpha" in {row["effort"] for row in snap_two["efforts"]}
        preview_root = environment_dir(primary.resolve()) / DATA_DIR / "project"
        assert preview_root.is_dir()
        assert preview_root.resolve() != primary.resolve()
    finally:
        first.down()
        second.down()
    _ = state_home


def test_unknown_seed_is_rejected_before_reset(tmp_path: Path, state_home: Path) -> None:
    sibling = _sibling(tmp_path / "sibling")
    runtime = DevRuntime(sibling)
    try:
        status = runtime.up()
        marker = environment_dir(sibling.resolve()) / DATA_DIR / "seed"
        before = marker.read_text(encoding="utf-8")
        config = sibling / "orchestra.toml"
        config.write_text(
            config.read_text(encoding="utf-8").replace('seed = "demo"', 'seed = "bogus"'),
            encoding="utf-8",
        )
        with pytest.raises(DevError, match="unknown seed"):
            runtime.reset()
        assert marker.read_text(encoding="utf-8") == before
        assert _fetch(status.preview_url)[0] == 200
    finally:
        runtime.down()
    _ = state_home


def test_missing_store_fails_closed(tmp_path: Path, state_home: Path) -> None:
    tree = _sibling(tmp_path / "tree")
    runtime = DevRuntime(tree)
    try:
        status = runtime.up()
        api = _service(status, "api")
        store = environment_dir(tree.resolve()) / DATA_DIR / "project" / ".canon"
        shutil.rmtree(store)
        code, body = _fetch(api.url.rstrip("/") + "/api/snapshot")
        assert code >= 400
        assert b"e2e-alpha" not in body
        page = _fetch(status.preview_url.rstrip("/") + "/api/snapshot")
        assert page[0] >= 400
    finally:
        runtime.down()
    _ = state_home


def test_frontend_and_backend_edits_reload(tmp_path: Path, state_home: Path) -> None:
    tree = _sibling(tmp_path / "tree")
    runtime = DevRuntime(tree)
    index = tree / "dashboard" / "frontend" / "index.html"
    backend = tree / "dashboard" / "backend" / "server" / "app.py"
    original_index = index.read_text(encoding="utf-8")
    original_backend = backend.read_text(encoding="utf-8")
    try:
        status = runtime.up()
        web = status.preview_url.rstrip("/")
        api = _service(status, "api")
        token = "preview-reload-token-frontend"
        index.write_text(
            original_index.replace("</title>", f"{token}</title>", 1), encoding="utf-8"
        )
        deadline = time.time() + 20
        seen = b""
        while time.time() < deadline:
            seen = _fetch(web + "/")[1]
            if token.encode() in seen:
                break
            time.sleep(0.2)
        assert token.encode() in seen
        probe = api.url.rstrip("/") + "/api/preview-reload"
        assert _fetch(probe)[0] == 404
        marker = "preview-reload-token-backend"
        anchor = "    register_error_handlers(app)\n"
        assert anchor in original_backend
        route = (
            '    app.add_api_route("/api/preview-reload", '
            f'lambda: {{"marker": "{marker}"}}, methods=["GET"])\n'
        )
        backend.write_text(original_backend.replace(anchor, anchor + route, 1), encoding="utf-8")
        deadline = time.time() + 30
        reloaded = b""
        while time.time() < deadline:
            try:
                code, body = _fetch(probe)
            except (OSError, http.client.HTTPException):
                code, body = 0, b""
            if code == 200:
                reloaded = body
                break
            time.sleep(0.3)
        assert json.loads(reloaded or b"{}") == {"marker": marker}
        assert _json(web + "/api/preview-reload") == {"marker": marker}
        assert _fetch(api.url.rstrip("/") + "/api/token")[0] == 200
    finally:
        index.write_text(original_index, encoding="utf-8")
        backend.write_text(original_backend, encoding="utf-8")
        runtime.down()
    _ = state_home


def test_preview_uses_fake_github_not_a_real_remote(tmp_path: Path, state_home: Path) -> None:
    tree = _sibling(tmp_path / "tree")
    runtime = DevRuntime(tree)
    try:
        runtime.up()
        fake = environment_dir(tree.resolve()) / DATA_DIR / "bin" / "gh"
        assert fake.is_file()
        text = fake.read_text(encoding="utf-8")
        assert "pull-requests.json" in text
        rows = json.loads((fake.parent / "pull-requests.json").read_text(encoding="utf-8"))
        assert rows
    finally:
        runtime.down()
    _ = state_home


def _open(session: JobDevSession) -> None:
    session.open()
    peers = session.peers
    if peers is not None:
        with peers.launching() as bind:
            bind(os.getpid())


def _edit_job_up(tree: Path, job: str) -> tuple[JobDevSession, dict[str, object]]:
    session = JobDevSession(job, (tree,), tools="edit", trusted_base="HEAD", require_confine=True)
    _open(session)
    started = subprocess.run(
        [session.environment()["ORCHESTRA_DEV_CLIENT"], "up"],
        check=False,
        capture_output=True,
        text=True,
        timeout=600,
    )
    if started.returncode != 0:
        session.close()
        raise AssertionError(started.stdout + started.stderr)
    return session, json.loads(started.stdout)["result"]


def test_edit_job_prepares_and_serves_the_dashboard(
    tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    probe = probe_sandbox()
    assert probe.available, probe.reason
    host_cache = tmp_path / "host-npm-cache"
    monkeypatch.setenv("npm_config_cache", str(host_cache))
    tree = _sibling(tmp_path / "tree")
    modules = tree / "dashboard" / "frontend" / "node_modules"
    if modules.is_symlink():
        modules.unlink()
    assert not modules.exists()
    env_dir = environment_dir(tree.resolve())
    for job in ("build-a", "fix-a"):
        if job == "fix-a":
            (modules / LOCK_STAMP).unlink()
            (modules / "stale-package").mkdir()
        session, result = _edit_job_up(tree, job)
        try:
            assert result["state"] == "healthy"
            assert result["owner"] == f"job:{job}"
            preview = str(result["preview_url"]).rstrip("/")
            assert _fetch(preview + "/")[0] == 200
            snapshot = _json(preview + "/api/snapshot")
            assert isinstance(snapshot, dict)
            assert "e2e-alpha" in {row["effort"] for row in snapshot["efforts"]}
            assert (modules / ".bin" / "vite").exists()
            assert (modules / LOCK_STAMP).is_file()
            assert not (modules / "stale-package").exists()
            assert any((env_dir / "tmp" / "npm-cache").iterdir())
            assert not host_cache.exists()
            assert (env_dir / DATA_DIR / "project").is_dir()
        finally:
            failures = session.close()
        assert failures == ()
        assert list((env_dir / DATA_DIR).iterdir()) == []
        assert list((env_dir / "tmp").iterdir()) == []
        assert not (env_dir / "metadata.json").exists()
    _ = state_home


def test_preview_web_requires_its_own_api_address(tmp_path: Path) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = {key: value for key, value in os.environ.items() if not key.startswith("ORCHESTRA_DEV_")}
    env.update(
        ORCHESTRA_DEV_PORT=str(port),
        ORCHESTRA_DEV_WORKTREE=str(tmp_path),
        DASHBOARD_API_TARGET="http://127.0.0.1:8765",
    )
    served = subprocess.run(
        [sys.executable, "-m", "dashboard.dev", "web"],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert served.returncode == 1
    assert "preview proxy target is missing" in served.stderr


def test_down_stops_an_api_worker_orphaned_by_its_reloader(
    tmp_path: Path, state_home: Path
) -> None:
    tree = _sibling(tmp_path / "tree")
    runtime = DevRuntime(tree)
    try:
        status = runtime.up()
        api = _service(status, "api")
        env_dir = environment_dir(tree.resolve())
        log = (env_dir / "logs" / "api.log").read_text(encoding="utf-8", errors="replace")
        reloader = re.search(r"Started reloader process \[(\d+)\]", log)
        worker = re.search(r"Started server process \[(\d+)\]", log)
        assert reloader is not None and worker is not None, log
        metadata = read_metadata(env_dir)
        assert metadata is not None
        marker = str(metadata["marker"])
        worker_pid = int(worker.group(1))
        assert process_marker(worker_pid) == f"{marker}:api"
        os.kill(int(reloader.group(1)), signal.SIGKILL)
        deadline = time.time() + 10
        while time.time() < deadline and runtime.status().state != "failed":
            time.sleep(0.1)
        assert runtime.status().state == "failed"
        assert process_alive(worker_pid)
        assert runtime.down().state == "stopped"
        assert not process_alive(worker_pid)
        assert owned_processes(marker) == ()
        with pytest.raises(OSError):
            _fetch(api.url.rstrip("/") + "/api/token")
    finally:
        runtime.down()
    _ = state_home
