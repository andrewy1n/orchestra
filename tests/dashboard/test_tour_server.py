from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from orchestra.canon.workspace import Access, Workspace

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "dashboard" / "frontend" / "e2e" / "tour" / "server.py"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _tree(tmp_path: Path) -> tuple[Path, Path]:
    tree = tmp_path / "tree"
    dashboard = tree / "dashboard"
    dashboard.mkdir(parents=True)
    shutil.copy(ROOT / "dashboard" / "__init__.py", dashboard / "__init__.py")
    for package in ("backend", "dev"):
        shutil.copytree(ROOT / "dashboard" / package, dashboard / package)
    dist = dashboard / "frontend" / "dist"
    dist.mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><p>NAMED TREE</p>", encoding="utf-8")
    marker = tmp_path / "seeded"
    seeds = dashboard / "dev" / "seeds.py"
    seeds.write_text(
        seeds.read_text(encoding="utf-8")
        + "\n_seed_original = seed\n"
        + "def seed(*args, **kwargs):\n"
        + f"    Path({str(marker)!r}).write_text('seeded', encoding='utf-8')\n"
        + "    return _seed_original(*args, **kwargs)\n",
        encoding="utf-8",
    )
    return tree, marker


def _request(url: str, data: object | None = None) -> tuple[int, bytes]:
    payload = None
    headers = {}
    if data is not None:
        payload = json.dumps(data).encode("utf-8")
        headers["content-type"] = "application/json"
    request = urllib.request.Request(url, data=payload, headers=headers)
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.status, response.read()


def test_tour_server_applies_data_with_the_named_tree(tmp_path: Path) -> None:
    tree, marker = _tree(tmp_path)
    store = tmp_path / "store"
    port = _free_port()
    env = {
        **os.environ,
        "ORCHESTRA_TOUR_TREE": str(tree),
    }
    for key in ("CANON_STORE", "ORCHESTRA_STORE", "ORCHESTRA_JOB"):
        env.pop(key, None)
    process = subprocess.Popen(
        [sys.executable, str(SERVER), "--port", str(port), "--store", str(store)],
        cwd=ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        base = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise AssertionError(process.stderr.read() if process.stderr else "server exited")
            try:
                status, _ = _request(f"{base}/api/token")
                if status == 200:
                    break
            except OSError:
                time.sleep(0.2)
        else:
            raise AssertionError("server did not start")
        assert marker.read_text(encoding="utf-8") == "seeded"
        status, body = _request(f"{base}/")
        assert status == 200
        assert b"NAMED TREE" in body
        status, _ = _request(
            f"{base}/__tour__/seed",
            {
                "operations": [
                    {
                        "op": "create",
                        "type": "composer:idea",
                        "subject": "tour-seeded",
                        "payload": {"status": "open", "kind": "deliver"},
                        "body": "A tour seeded idea.",
                    }
                ],
                "files": {"nested/marker.txt": "from seed"},
                "live": "agent",
                "review": "refused",
            },
        )
        assert status == 200
        assert (store / "nested" / "marker.txt").read_text(encoding="utf-8") == "from seed"
        project = Workspace.resolve(store, access=Access.READ).open()
        assert project.find("composer:idea", "tour-seeded") is not None
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=10)
