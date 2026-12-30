from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
from importlib import metadata
from pathlib import Path

import pytest

from dashboard.dev.errors import DashboardDevError
from dashboard.dev.prepare import LOCK_STAMP, prepare_frontend
from orchestra.conductor.verification.review.visual_evidence import prepare_base_capture
from orchestra.config.project_config import load_project_config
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


def _checkout_env(tree: Path) -> dict[str, str]:
    """Return an environment whose uv and Python imports belong to `tree` alone."""
    dropped = {
        "PYTHONPATH",
        "PYTEST_ADDOPTS",
        "ORCHESTRA_PINNED_CODE",
        "VIRTUAL_ENV",
        "UV_PROJECT_ENVIRONMENT",
        "UV_NO_SYNC",
    }
    env = {key: value for key, value in os.environ.items() if key not in dropped}
    env["UV_PROJECT_ENVIRONMENT"] = str(tree / ".venv")
    env["PYTHONPATH"] = str(tree)
    return env


def _host_install() -> str:
    return metadata.distribution("orchestra").read_text("direct_url.json") or ""


def test_backend_only_setup_skips_frontend_install(tmp_path: Path) -> None:
    config = load_project_config(REPO)
    assert config.deliver.worktree_setup is None
    tree = _fresh_checkout(tmp_path)
    assert not (tree / "dashboard" / "frontend" / "node_modules").exists()
    result = subprocess.run(
        [sys.executable, "-c", "from dashboard.backend.server.app import create_app"],
        cwd=tree,
        env=_checkout_env(tree),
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
        env=_checkout_env(tree),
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


def _unstamped_frontend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    frontend = tmp_path / "dashboard" / "frontend"
    dependency = frontend / "dep"
    dependency.mkdir(parents=True)
    (dependency / "package.json").write_text(
        json.dumps({"name": "dep", "version": "1.0.0"}), encoding="utf-8"
    )
    manifest = {"name": "fixture", "version": "1.0.0", "dependencies": {"dep": "file:dep"}}
    (frontend / "package.json").write_text(json.dumps({**manifest, "private": True}))
    lock = {
        "name": "fixture",
        "version": "1.0.0",
        "lockfileVersion": 3,
        "requires": True,
        "packages": {
            "": manifest,
            "dep": {"version": "1.0.0"},
            "node_modules/dep": {"resolved": "dep", "link": True},
        },
    }
    (frontend / "package-lock.json").write_text(json.dumps(lock), encoding="utf-8")
    binaries = frontend / "node_modules" / ".bin"
    binaries.mkdir(parents=True)
    (binaries / "vite").write_text("stale", encoding="utf-8")
    (frontend / "node_modules" / "stale-package").mkdir()
    monkeypatch.setenv("ORCHESTRA_DEV_WORKTREE", str(tmp_path))
    monkeypatch.setenv("npm_config_cache", str(tmp_path / "npm-cache"))
    monkeypatch.setenv("npm_config_offline", "true")
    return frontend


def test_missing_stamp_reinstalls_locked_dependencies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    frontend = _unstamped_frontend(tmp_path, monkeypatch)
    prepare_frontend(build=False)
    modules = frontend / "node_modules"
    assert not (modules / "stale-package").exists()
    assert (modules / "dep" / "package.json").is_file()
    digest = hashlib.sha256((frontend / "package-lock.json").read_bytes()).hexdigest()
    assert (modules / LOCK_STAMP).read_text(encoding="utf-8").strip() == digest
    (modules / "kept").write_text("kept", encoding="utf-8")
    prepare_frontend(build=False)
    assert (modules / "kept").is_file()


def test_failed_install_without_a_stamp_records_no_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    frontend = _unstamped_frontend(tmp_path, monkeypatch)
    manifest = json.loads((frontend / "package.json").read_text(encoding="utf-8"))
    manifest["dependencies"]["unlocked"] = "1.0.0"
    (frontend / "package.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(DashboardDevError, match="npm ci failed"):
        prepare_frontend(build=False)
    assert not (frontend / "node_modules" / LOCK_STAMP).exists()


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


def test_capture_uses_the_same_port_as_the_imported_playwright_config(tmp_path: Path) -> None:
    tree = _fresh_checkout(tmp_path)
    frontend = tree / "dashboard" / "frontend"
    prepared = subprocess.run(
        [sys.executable, "-m", "dashboard.dev", "prepare-deps"],
        cwd=REPO,
        env={**os.environ, "ORCHESTRA_DEV_WORKTREE": str(tree)},
        capture_output=True,
        text=True,
        check=False,
        timeout=1800,
    )
    assert prepared.returncode == 0, prepared.stdout + prepared.stderr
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
    command = ["node", "--experimental-strip-types", "--input-type=module", "-e", script]
    result = subprocess.run(
        command,
        cwd=frontend,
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
        command,
        cwd=frontend,
        capture_output=True,
        text=True,
        check=False,
        env={**unset, "E2E_PORT": payload["published"]},
    )
    assert reloaded.returncode == 0, reloaded.stdout + reloaded.stderr
    worker = json.loads(reloaded.stdout.strip().splitlines()[-1])
    assert worker["captureBase"] == payload["e2eUrl"]
    assert worker["captureUrl"] == payload["e2eUrl"]


_ISOLATION_SPEC = """\
import fs from "node:fs";
import path from "node:path";
import { expect, test } from "@playwright/test";

test("serves its own fixture server", async ({ request, baseURL }) => {
	const shared = process.env.ISOLATION_DIR ?? "";
	const name = process.env.ISOLATION_NAME ?? "";
	expect(baseURL).toBeTruthy();
	fs.writeFileSync(path.join(shared, `${name}.tmp`), baseURL ?? "");
	fs.renameSync(path.join(shared, `${name}.tmp`), path.join(shared, `${name}.url`));
	const other = path.join(shared, `${process.env.ISOLATION_OTHER}.url`);
	await expect.poll(() => fs.existsSync(other), { timeout: 120_000 }).toBe(true);
	const sibling = fs.readFileSync(other, "utf8");
	expect(sibling).not.toBe(baseURL);
	expect((await request.get("/")).ok()).toBe(true);
	expect((await request.get("/api/token")).ok()).toBe(true);
	expect((await request.get(`${sibling}/api/token`)).ok()).toBe(true);
	fs.writeFileSync(path.join(shared, `${name}.done`), "done");
	const finished = path.join(shared, `${process.env.ISOLATION_OTHER}.done`);
	await expect.poll(() => fs.existsSync(finished), { timeout: 60_000 }).toBe(true);
});
"""


def test_parallel_playwright_runs_serve_isolated_fixture_servers(tmp_path: Path) -> None:
    tree = _fresh_checkout(tmp_path)
    frontend = tree / "dashboard" / "frontend"
    prepared = subprocess.run(
        [sys.executable, "-m", "dashboard.dev", "prepare-e2e"],
        cwd=REPO,
        env={**os.environ, "ORCHESTRA_DEV_WORKTREE": str(tree)},
        capture_output=True,
        text=True,
        check=False,
        timeout=1800,
    )
    assert prepared.returncode == 0, prepared.stdout + prepared.stderr
    (frontend / "e2e" / "isolation.spec.ts").write_text(_ISOLATION_SPEC, encoding="utf-8")
    shared = tmp_path / "shared"
    shared.mkdir()
    installed = _host_install()
    base_env = _checkout_env(tree)
    base_env.pop("E2E_PORT", None)
    synced = subprocess.run(
        ["uv", "run", "python", "-c", "import orchestra; print(orchestra.__file__)"],
        cwd=tree,
        env=base_env,
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    assert synced.returncode == 0, synced.stdout + synced.stderr
    assert Path(synced.stdout.strip()).resolve().is_relative_to(tree.resolve())
    base_env["PLAYWRIGHT_BROWSERS_PATH"] = str(tmp_path / "no-browsers")
    base_env["ISOLATION_DIR"] = str(shared)
    runs = [
        subprocess.Popen(
            [
                str(frontend / "node_modules" / ".bin" / "playwright"),
                "test",
                r"/isolation\.spec\.ts$",
                "--reporter=list",
                f"--output={tmp_path / f'results-{name}'}",
            ],
            cwd=frontend,
            env={**base_env, "ISOLATION_NAME": name, "ISOLATION_OTHER": other},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        for name, other in (("one", "two"), ("two", "one"))
    ]
    try:
        outputs = [run.communicate(timeout=300)[0] for run in runs]
    finally:
        for run in runs:
            if run.poll() is None:
                run.kill()
                run.wait(timeout=10)
    for run, output in zip(runs, outputs, strict=True):
        assert run.returncode == 0, output
        assert "1 passed" in output
    first = (shared / "one.url").read_text(encoding="utf-8")
    second = (shared / "two.url").read_text(encoding="utf-8")
    assert first.startswith("http://127.0.0.1:")
    assert second.startswith("http://127.0.0.1:")
    assert first != second
    assert _host_install() == installed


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
    tree = _fresh_checkout(tmp_path)
    frontend = tree / "dashboard" / "frontend"
    base_scripts = dict(scripts)
    del base_scripts["prepare-e2e"]
    del base_scripts["pree2e"]
    base_scripts["precapture"] = scripts["precapture"].replace(
        "npm run prepare-e2e", "npm run build"
    )
    (frontend / "package.json").write_text(
        json.dumps({**package, "scripts": base_scripts}, indent=2), encoding="utf-8"
    )
    git = Git(tree)
    git.text("commit", "-qam", "base without frontend preparation")
    assert not (frontend / "node_modules").exists()
    prepare_base_capture(REPO, tree, config)
    assert (frontend / "node_modules" / ".bin" / "vite").exists()
    assert (frontend / "node_modules" / LOCK_STAMP).is_file()
    assert (frontend / "dist" / "index.html").is_file()
    assert capture.command is not None
    captured = subprocess.run(
        ["sh", "-c", f"{capture.command} -- --list"],
        cwd=tree / (capture.cwd or "."),
        env=_checkout_env(tree),
        capture_output=True,
        text=True,
        check=False,
        timeout=1800,
    )
    assert captured.returncode == 0, captured.stdout + captured.stderr
    assert "screens.capture.ts" in captured.stdout
    assert (tree / ".suite" / "capture").is_dir()
    assert (frontend / "node_modules").is_dir()
    assert (frontend / "dist" / "index.html").is_file()


def test_packaging_tests_build_a_missing_frontend_in_a_clean_checkout(tmp_path: Path) -> None:
    tree = _fresh_checkout(tmp_path)
    frontend = tree / "dashboard" / "frontend"
    assert not (frontend / "dist").exists()
    installed = _host_install()
    env = _checkout_env(tree)
    ran = subprocess.run(
        [
            "uv",
            "run",
            "python",
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "-n",
            "2",
            "tests/packaging/test_wheel_smoke.py::test_frontend_bundle_is_built",
            "tests/packaging/test_wheel_smoke.py::test_missing_provider_matrix_fails",
        ],
        cwd=tree,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=1800,
    )
    assert ran.returncode == 0, ran.stdout + ran.stderr
    assert "2 passed" in ran.stdout
    assert (frontend / "dist" / "index.html").is_file()
    assert (frontend / "node_modules" / LOCK_STAMP).is_file()
    assert (tree / ".venv").is_dir()
    assert _host_install() == installed
