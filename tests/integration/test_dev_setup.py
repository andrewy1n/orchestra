from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

from orchestra.canon.project_config import load_project_config
from orchestra.conductor.verification.review.visual_evidence import prepare_base_capture
from orchestra.tools.git import Git

REPO = Path(__file__).resolve().parents[2]
FRONTEND = REPO / "dashboard" / "frontend"
_SKIP = {".git", ".venv", "node_modules", "dist", ".tmp-dev", "__pycache__", ".suite"}


def _fresh_checkout(tmp_path: Path) -> Path:
    tree = tmp_path / "fresh"
    shutil.copytree(
        REPO,
        tree,
        ignore=shutil.ignore_patterns(*_SKIP),
        symlinks=True,
    )
    git = Git(tree)
    git.text("init", "-q")
    git.text("config", "user.email", "test@example.com")
    git.text("config", "user.name", "test")
    git.text("add", "-A")
    git.text("commit", "-qm", "fresh checkout")
    return tree


def test_backend_only_setup_skips_frontend_install(tmp_path: Path) -> None:
    config = load_project_config(REPO)
    assert config.deliver.worktree_setup is None
    tree = _fresh_checkout(tmp_path)
    assert not (tree / "dashboard" / "frontend" / "node_modules").exists()
    result = subprocess.run(
        [sys.executable, "-c", "from dashboard.backend.server.app import create_app"],
        cwd=tree,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert not (tree / "dashboard" / "frontend" / "node_modules").exists()
    assert not (tree / "dashboard" / "frontend" / "dist").exists()


def test_preview_and_checks_prepare_locked_frontend(tmp_path: Path) -> None:
    tree = _fresh_checkout(tmp_path)
    frontend = tree / "dashboard" / "frontend"
    assert not (frontend / "node_modules").exists()
    prepared = subprocess.run(
        ["uv", "run", "python", "-m", "dashboard.dev", "prepare-e2e"],
        cwd=tree,
        capture_output=True,
        text=True,
        check=False,
        timeout=1800,
    )
    assert prepared.returncode == 0, prepared.stdout + prepared.stderr
    assert (frontend / "node_modules").is_dir()
    assert (frontend / "dist" / "index.html").is_file()
    stamp = frontend / "node_modules" / ".orchestra-lock-sha256"
    assert stamp.is_file()


def test_prepare_failure_does_not_reuse_stale_build(tmp_path: Path) -> None:
    frontend = tmp_path / "dashboard" / "frontend"
    frontend.mkdir(parents=True)
    (frontend / "package.json").write_text('{"name":"broken","private":true}\n', encoding="utf-8")
    dist = frontend / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("stale", encoding="utf-8")
    env = {**os.environ, "ORCHESTRA_DEV_WORKTREE": str(tmp_path)}
    failed = subprocess.run(
        ["uv", "run", "python", "-m", "dashboard.dev", "prepare-build"],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert failed.returncode != 0
    assert not (frontend / "dist" / "index.html").exists()


def test_playwright_and_capture_allocate_distinct_ports_when_unset() -> None:
    script = """
import { allocateLoopbackPort } from "./e2e/port.ts";
const first = await allocateLoopbackPort();
const second = await allocateLoopbackPort();
if (first === second) {
  throw new Error("allocated the same port twice");
}
console.log(JSON.stringify({ first, second }));
"""
    result = subprocess.run(
        ["node", "--experimental-strip-types", "-e", script],
        cwd=FRONTEND,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        result = subprocess.run(
            ["npx", "tsx", "-e", script],
            cwd=FRONTEND,
            capture_output=True,
            text=True,
            check=False,
        )
    assert result.returncode == 0, result.stdout + result.stderr
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert payload["first"] != payload["second"]
    e2e = (FRONTEND / "playwright.config.ts").read_text(encoding="utf-8")
    capture = (FRONTEND / "playwright.capture.config.ts").read_text(encoding="utf-8")
    assert "e2ePort" in e2e
    assert "e2ePort" in capture
    assert "reuseExistingServer: false" in e2e
    assert "reuseExistingServer: false" in capture


def test_capture_uses_the_same_port_as_the_imported_playwright_config() -> None:
    script = """
import e2e from "./playwright.config.ts";
import capture from "./playwright.capture.config.ts";
const captureServer = Array.isArray(capture.webServer) ? capture.webServer[0] : capture.webServer;
console.log(JSON.stringify({
  e2eUrl: e2e.use?.baseURL ?? null,
  captureBase: capture.use?.baseURL ?? null,
  captureUrl: captureServer?.url ?? null,
  published: process.env.E2E_PORT ?? null,
}));
"""
    unset = {key: value for key, value in os.environ.items() if key != "E2E_PORT"}
    result = subprocess.run(
        ["node", "--experimental-strip-types", "-e", script],
        cwd=FRONTEND,
        capture_output=True,
        text=True,
        check=False,
        env=unset,
    )
    if result.returncode != 0:
        result = subprocess.run(
            ["npx", "tsx", "-e", script],
            cwd=FRONTEND,
            capture_output=True,
            text=True,
            check=False,
            env=unset,
        )
    assert result.returncode == 0, result.stdout + result.stderr
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert payload["e2eUrl"]
    assert payload["captureBase"] == payload["e2eUrl"]
    assert payload["captureUrl"] == payload["e2eUrl"]
    assert payload["published"]
    assert payload["e2eUrl"].endswith(f":{payload['published']}")
    reloaded = subprocess.run(
        ["node", "--experimental-strip-types", "-e", script],
        cwd=FRONTEND,
        capture_output=True,
        text=True,
        check=False,
        env={**unset, "E2E_PORT": payload["published"]},
    )
    assert reloaded.returncode == 0, reloaded.stdout + reloaded.stderr
    worker = json.loads(reloaded.stdout.strip().splitlines()[-1])
    assert worker["captureBase"] == payload["e2eUrl"]
    assert worker["captureUrl"] == payload["e2eUrl"]


def test_explicit_e2e_port_binds_strictly() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        port = int(sock.getsockname()[1])
        result = subprocess.run(
            [sys.executable, str(FRONTEND / "e2e" / "serve.py"), "--port", str(port)],
            cwd=FRONTEND,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    assert result.returncode != 0
    assert "cannot bind" in (result.stdout + result.stderr)


def test_base_capture_command_prepares_the_frontend(tmp_path: Path) -> None:
    package = json.loads((FRONTEND / "package.json").read_text(encoding="utf-8"))
    scripts = package["scripts"]
    assert "prepare-e2e" in scripts["precapture"]
    config = load_project_config(REPO)
    capture = config.checks["frontend-capture"]
    assert capture.command == "npm run capture"
    assert capture.cwd == "dashboard/frontend"
    git = Git(REPO)
    revision = git.merge_base("main", git.head())
    tree = tmp_path / "merge-base"
    cloned = subprocess.run(
        ["git", "clone", "--no-checkout", str(REPO), str(tree)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert cloned.returncode == 0, cloned.stdout + cloned.stderr
    checked_out = subprocess.run(
        ["git", "-C", str(tree), "checkout", "--detach", revision],
        capture_output=True,
        text=True,
        check=False,
    )
    assert checked_out.returncode == 0, checked_out.stdout + checked_out.stderr
    frontend = tree / "dashboard" / "frontend"
    assert not (frontend / "node_modules").exists()
    prepare_base_capture(REPO, tree, config)
    assert (frontend / "node_modules" / ".bin" / "vite").exists()
    assert (frontend / "dist" / "index.html").is_file()
    assert capture.command is not None
    captured = subprocess.run(
        ["sh", "-c", capture.command],
        cwd=tree / (capture.cwd or "."),
        capture_output=True,
        text=True,
        check=False,
        timeout=1800,
    )
    assert captured.returncode == 0, captured.stdout + captured.stderr
    assert (frontend / "node_modules").is_dir()
    assert (frontend / "dist" / "index.html").is_file()
