from __future__ import annotations

import json
import shutil
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from orchestra.conductor.dev import DevError, DevRuntime
from orchestra.conductor.dev.paths import environment_dir
from orchestra.conductor.dev.store import DATA_DIR
from orchestra.conductor.dev.types import EnvironmentStatus, ServiceStatus
from orchestra.tools.git import Git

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
    monkeypatch.delenv("ORCHESTRA_STORE", raising=False)
    monkeypatch.delenv("CANON_STORE", raising=False)
    monkeypatch.delenv("DASHBOARD_API_TARGET", raising=False)
    monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", str((REPO / ".venv").resolve()))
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


def test_two_previews_proxy_to_their_own_api(tmp_path: Path, state_home: Path) -> None:
    primary = _sibling(tmp_path / "one")
    sibling = _sibling(tmp_path / "two")
    first = DevRuntime(primary)
    second = DevRuntime(sibling)
    try:
        one = first.up()
        two = second.up()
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
        backend.write_text(original_backend + "\n# preview-reload-backend\n", encoding="utf-8")
        deadline = time.time() + 30
        reloaded = False
        log_path = environment_dir(tree.resolve()) / "logs" / "api.log"
        while time.time() < deadline:
            log = (
                log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else ""
            )
            if "reload" in log.lower() or "Reloading" in log:
                reloaded = True
                break
            time.sleep(0.3)
        assert _fetch(api.url.rstrip("/") + "/api/token")[0] == 200
        assert reloaded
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
