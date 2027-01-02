#!/usr/bin/env python3
"""Paired demonstration of isolated delivery previews."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import urllib.request
from collections.abc import Callable, Mapping
from pathlib import Path

import orchestra
from orchestra.conductor.verification.review.demo_probe import run_probe
from orchestra.tools.cli_tool import CliTool
from orchestra.tools.git import Git
from orchestra.tools.pinned_code import PIN_ENV

Revision = str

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


def _repo(root: Path) -> Path:
    root.mkdir()
    git = Git(root)
    git.text("init", "-q")
    git.text("config", "user.email", "probe@example.com")
    git.text("config", "user.name", "probe")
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
    git.text("add", "-A")
    git.text("commit", "-qm", "init")
    return root


def _unsupported(revision: Revision, detail: str) -> dict[str, object]:
    return {
        "title": "Delivery preview isolation",
        "short": "unsupported",
        "trigger": "temporary project",
        "summary": f"{revision} cannot isolate delivery previews",
        "kind": "text",
        "output": detail,
        "files": [],
    }


def _capability() -> tuple[bool, str]:
    try:
        from orchestra.stage.deliver.dev_session import JobDevSession
    except Exception as error:  # noqa: BLE001 -- the probe returns the error text
        return False, f"{type(error).__name__}: {error}"
    _ = JobDevSession
    return True, ""


def _fetch(url: str) -> str:
    with urllib.request.urlopen(url, timeout=2) as response:
        return response.read().decode()


def _open(session: object) -> None:
    session.open()  # type: ignore[attr-defined]
    peers = session.peers  # type: ignore[attr-defined]
    if peers is not None:
        with peers.launching() as bind:
            bind(os.getpid())


def _client(session: object, *args: str) -> dict[str, object]:
    environment = session.environment()  # type: ignore[attr-defined]
    completed = CliTool(Path.cwd(), timeout=60).capture_group(
        [environment["ORCHESTRA_DEV_CLIENT"], *args]
    )
    if completed.returncode != 0:
        raise RuntimeError(completed.stdout + completed.stderr)
    loaded = json.loads(completed.stdout)
    if not isinstance(loaded, dict):
        raise RuntimeError("client returned a non-object")
    return loaded


def _parallel(revision: Revision) -> Mapping[str, object]:
    available, detail = _capability()
    if not available:
        snapshot = _unsupported(revision, detail)
        snapshot["title"] = "Parallel previews stay isolated"
        snapshot["short"] = "Two worktrees keep separate fixtures"
        return snapshot
    from orchestra.conductor.dev.paths import environment_dir
    from orchestra.stage.deliver.dev_session import JobDevSession

    with tempfile.TemporaryDirectory(prefix="dev-probe-") as raw:
        root = Path(raw)
        os.environ["XDG_STATE_HOME"] = str(root / "state")
        first_tree = _repo(root / "one")
        second_tree = _repo(root / "two")
        live = root / "live-store"
        live.mkdir()
        sentinel = live / "canon.db"
        sentinel.write_text("live\n", encoding="utf-8")
        first = JobDevSession(
            "probe-a", (first_tree,), tools="edit", trusted_base="HEAD", require_confine=True
        )
        second = JobDevSession(
            "probe-b", (second_tree,), tools="edit", trusted_base="HEAD", require_confine=True
        )
        _open(first)
        _open(second)
        try:
            one = _client(first, "up")
            again = _client(first, "up")
            two = _client(second, "up")
            url_one = str(one["result"]["preview_url"])  # type: ignore[index]
            url_again = str(again["result"]["preview_url"])  # type: ignore[index]
            url_two = str(two["result"]["preview_url"])  # type: ignore[index]
            data = environment_dir(first_tree.resolve()) / "data" / "value.txt"
            data.write_text("mutated", encoding="utf-8")
            mutated = _fetch(url_one)
            reset = _client(first, "reset")
            restored = _fetch(str(reset["result"]["preview_url"]))  # type: ignore[index]
            sibling = _fetch(url_two)
            sibling_value = (
                environment_dir(second_tree.resolve()) / "data" / "value.txt"
            ).read_text(encoding="utf-8")
            output = (
                f"repeat-up {url_one == url_again}\n"
                f"mutated {mutated}\n"
                f"reset {restored}\n"
                f"sibling {sibling} {sibling_value}\n"
                f"live {sentinel.read_text(encoding='utf-8').strip()}\n"
            )
        finally:
            first.close()
            second.close()
    return {
        "title": "Parallel previews stay isolated",
        "short": "Two worktrees keep separate fixtures",
        "trigger": "two temporary worktrees",
        "summary": "reset restores one fixture and leaves the sibling and live store",
        "kind": "text",
        "output": output,
        "files": [],
    }


def _cancel(revision: Revision) -> Mapping[str, object]:
    available, detail = _capability()
    if not available:
        snapshot = _unsupported(revision, detail)
        snapshot["title"] = "Cancelling one owner leaves the sibling"
        snapshot["short"] = "One preview stops and the other still answers"
        return snapshot
    from orchestra.stage.deliver.dev_session import JobDevSession

    with tempfile.TemporaryDirectory(prefix="dev-probe-") as raw:
        root = Path(raw)
        os.environ["XDG_STATE_HOME"] = str(root / "state")
        first_tree = _repo(root / "one")
        second_tree = _repo(root / "two")
        first = JobDevSession(
            "probe-a", (first_tree,), tools="edit", trusted_base="HEAD", require_confine=True
        )
        second = JobDevSession(
            "probe-b", (second_tree,), tools="edit", trusted_base="HEAD", require_confine=True
        )
        _open(first)
        _open(second)
        try:
            one = _client(first, "up")
            two = _client(second, "up")
            url_one = str(one["result"]["preview_url"])  # type: ignore[index]
            url_two = str(two["result"]["preview_url"])  # type: ignore[index]
            first.close()
            stopped = "stopped"
            try:
                _fetch(url_one)
                stopped = "still-up"
            except OSError:
                stopped = "stopped"
            sibling = _fetch(url_two)
            output = f"cancelled {stopped}\nsibling {sibling}\n"
        finally:
            first.close()
            second.close()
    return {
        "title": "Cancelling one owner leaves the sibling",
        "short": "One preview stops and the other still answers",
        "trigger": "cancel one job session",
        "summary": "the cancelled preview stops and the sibling still answers",
        "kind": "text",
        "output": output,
        "files": [],
    }


def main() -> None:
    # The delivery driver pins its own code, but this probe demonstrates the revision it imported.
    os.environ[PIN_ENV] = str(Path(orchestra.__file__).resolve().parents[1])
    scenarios: dict[str, Callable[[Revision], Mapping[str, object]]] = {
        "parallel-previews": _parallel,
        "cancel-owner": _cancel,
    }
    run_probe(scenarios)


if __name__ == "__main__":
    main()
