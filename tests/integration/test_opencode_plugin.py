"""Integration: the installed OpenCode plugin loads and runs the edit hook.

This drives a real ``opencode serve`` process against a temporary HOME. The
installer writes the plugin to the global OpenCode config root and the server
loads it. A fake local model then asks OpenCode to write a file, and the fake
``orchestra`` must receive ``hook-edit --opencode`` with the edited file on
standard input.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
OPENCODE = shutil.which("opencode")

pytestmark = pytest.mark.skipif(OPENCODE is None, reason="opencode is not installed")

FAKE_HOOK = """#!/bin/sh
printf '%s\\n' "$*" >> "$ORCHESTRA_HOOK_LOG"
cat >> "$ORCHESTRA_HOOK_LOG"
printf '\\n' >> "$ORCHESTRA_HOOK_LOG"
exit 0
"""

MODEL = "local/coder"


class FakeModel(ThreadingHTTPServer):
    """An OpenAI-compatible endpoint whose first tool-bearing reply writes ``target``."""

    def __init__(self, target: Path) -> None:
        super().__init__(("127.0.0.1", 0), _FakeModelHandler)
        self.target = target
        self.wrote = False
        self.lock = threading.Lock()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.server_port}/v1"

    def next_deltas(self, has_tools: bool) -> list[dict[str, object]]:
        with self.lock:
            if has_tools and not self.wrote:
                self.wrote = True
                arguments = json.dumps({"path": str(self.target), "content": "x = 1\n"})
                call = {"index": 0, "id": "call_1", "type": "function"}
                call["function"] = {"name": "write", "arguments": arguments}
                return [
                    {"role": "assistant", "tool_calls": [call]},
                    {"finish_reason": "tool_calls"},
                ]
        return [{"role": "assistant", "content": "done"}, {"finish_reason": "stop"}]


class _FakeModelHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        model = self.server
        assert isinstance(model, FakeModel)
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for delta in model.next_deltas(bool(request.get("tools"))):
            finish = delta.pop("finish_reason", None)
            choice = {"index": 0, "delta": delta, "finish_reason": finish}
            chunk = {"id": "c1", "object": "chat.completion.chunk", "created": 0, "model": "coder"}
            chunk["choices"] = [choice]
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")

    def log_message(self, format: str, *args: object) -> None:
        pass


def run_install(home: Path, project: Path) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(REPO_ROOT), env.get("PYTHONPATH", "")]).strip(
        os.pathsep
    )
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "orchestra.cli",
            "install",
            "--only",
            "opencode",
            "--global",
            "--copy",
            "--home",
            str(home),
        ],
        cwd=str(project),
        env=env,
        capture_output=True,
        text=True,
    )


def wait_for(path: Path, needles: tuple[str, ...], timeout: float = 15.0) -> str:
    deadline = time.monotonic() + timeout
    text = ""
    while time.monotonic() < deadline:
        if path.exists():
            text = path.read_text(encoding="utf-8", errors="replace")
            if all(needle in text for needle in needles):
                return text
        time.sleep(0.1)
    raise AssertionError(f"timed out waiting for {needles!r} in {path}:\n{text[-4000:]}")


def api(
    opencode: str,
    env: dict[str, str],
    url: str,
    password: str,
    *args: str,
) -> subprocess.CompletedProcess:
    command_env = dict(env)
    command_env["OPENCODE_PASSWORD"] = password
    return subprocess.run(
        [opencode, "api", "--server", url, *args],
        env=command_env,
        capture_output=True,
        text=True,
    )


def wait_for_plugin(
    opencode: str,
    env: dict[str, str],
    url: str,
    password: str,
    plugin_id: str,
    timeout: float = 30.0,
) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        listed = api(opencode, env, url, password, "GET", "/api/plugin")
        assert listed.returncode == 0, listed.stdout + listed.stderr
        if any(plugin["id"] == plugin_id for plugin in json.loads(listed.stdout)["data"]):
            return
        time.sleep(0.1)
    raise AssertionError(f"timed out waiting for plugin {plugin_id!r}")


def _group(pattern: str, text: str) -> str:
    match = re.search(pattern, text)
    if match is None:
        raise AssertionError(f"missing pattern {pattern!r}")
    return match.group(1)


def test_installed_opencode_plugin_runs_the_edit_hook(tmp_path: Path):
    if OPENCODE is None:
        pytest.skip("opencode is not installed")
    opencode = OPENCODE
    version = subprocess.run(
        [opencode, "--version"],
        env={"HOME": str(tmp_path), "PATH": os.environ["PATH"]},
        capture_output=True,
        text=True,
    )
    match = re.search(r"(?:^|\s)v?(\d+)\.\d+\.\d+", version.stdout)
    if not match or match.group(1) != "2":
        pytest.skip("this test requires OpenCode V2")

    home = tmp_path / "home"
    project = tmp_path / "project"
    fake_bin = tmp_path / "bin"
    project.mkdir()
    fake_bin.mkdir()
    hook_log = tmp_path / "hooks.log"
    server_log = tmp_path / "opencode.log"

    installed = run_install(home, project)
    assert installed.returncode == 0, installed.stdout + installed.stderr
    plugin = home / ".config" / "opencode" / "plugins" / "plugin.js"
    assert plugin.is_file()

    hook = fake_bin / "orchestra"
    hook.write_text(FAKE_HOOK, encoding="utf-8")
    hook.chmod(0o755)

    env = {
        "HOME": str(home),
        "PATH": os.pathsep.join([str(fake_bin), os.environ["PATH"]]),
        "ORCHESTRA_HOOK_LOG": str(hook_log),
    }

    target = project / "hello.py"
    model = FakeModel(target)
    threading.Thread(target=model.serve_forever, daemon=True).start()
    config_path = home / ".config" / "opencode" / "opencode.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["providers"] = {
        "local": {
            "package": "@opencode/ai/providers/openai-compatible",
            "settings": {"baseURL": model.base_url, "apiKey": "unused"},
            "models": {
                "coder": {
                    "capabilities": {"tools": True, "input": ["text"], "output": ["text"]},
                    "limit": {"context": 32768, "output": 4096},
                }
            },
        }
    }
    config_path.write_text(json.dumps(config), encoding="utf-8")

    with server_log.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            [opencode, "serve", "--port", "0", "--print-logs"],
            cwd=str(project),
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
    try:
        text = wait_for(
            server_log,
            ("server listening on http://", "server password "),
        )
        url = _group(r"server listening on (http://\S+)", text)
        password = _group(r"server password (\S+)", text)

        # OpenCode loads plugins asynchronously and no server handler waits for them.
        wait_for_plugin(opencode, env, url, password, "orchestra-hooks")

        agents = api(opencode, env, url, password, "GET", "/api/agent")
        assert agents.returncode == 0, agents.stdout + agents.stderr
        reviewer = [a for a in json.loads(agents.stdout)["data"] if a["id"] == "reviewer"]
        assert reviewer, server_log.read_text(encoding="utf-8", errors="replace")[-4000:]
        rules = reviewer[0]["permissions"]
        for action, effect in (
            ("read", "allow"),
            ("grep", "allow"),
            ("glob", "allow"),
            ("shell", "allow"),
            ("edit", "deny"),
            ("webfetch", "deny"),
        ):
            assert {"action": action, "resource": "*", "effect": effect} in rules

        run_env = dict(env)
        run_env["OPENCODE_PASSWORD"] = password
        ran = subprocess.run(
            [opencode, "run", "--server", url, "--auto", "--model", MODEL, "write hello.py"],
            cwd=str(project),
            env=run_env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert ran.returncode == 0, ran.stdout + ran.stderr
        assert target.read_text(encoding="utf-8") == "x = 1\n"

        text = wait_for(hook_log, ("hook-edit --opencode",))
        _, _, stdin_line = text.partition("hook-edit --opencode\n")
        assert json.loads(stdin_line.splitlines()[0]) == {"cwd": str(project), "file": str(target)}
        assert "hook-start" not in text and "hook-stop" not in text

        log_text = server_log.read_text(encoding="utf-8", errors="replace")
        assert "failed to load plugin" not in log_text
        assert str(plugin) in log_text
    finally:
        model.shutdown()
        model.server_close()
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)
