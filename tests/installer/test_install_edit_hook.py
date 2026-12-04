from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PLUGIN_SOURCE = REPO_ROOT / "hosts" / "opencode" / "plugin.js"

CLAUDE_COMMAND = "orchestra hook-edit --claude"
CLAUDE_MATCHER = "Edit|Write|MultiEdit"
CURSOR_COMMAND = "orchestra hook-edit --cursor"
CURSOR_MATCHER = "Write"
USER_COMMAND = "user-format-hook"

FAILING_EDIT_CONFIG = """\
[verify.unit]
runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]

[checks.lint-broken]
kind = "static"
command = "echo boom-detail; exit 1"

[levels.hook]
trigger = "edit"
budget = 60
checks = ["lint-broken"]
"""

FAKE_ORCHESTRA = """\
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

mode = os.environ["FAKE_ORCHESTRA_MODE"]
if mode == "early-exit":
    os._exit(0)
payload = json.loads(sys.stdin.read())
with open(os.environ["FAKE_ORCHESTRA_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps({"argv": sys.argv[1:], "stdin": payload}) + "\\n")
if mode == "feedback":
    print("orchestra edit checks did not pass: " + payload["file"])
if mode == "crash":
    print("invalid choice: hook-edit", file=sys.stderr)
    sys.exit(2)
if mode == "hang":
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    subprocess.Popen(["sleep", "30"])
    time.sleep(60)
if mode == "slow":
    try:
        time.sleep(60)
    except KeyboardInterrupt:
        Path(os.environ["FAKE_ORCHESTRA_LOG"] + ".cleaned").touch()
"""

PLUGIN_STUB = "export const Plugin = { define: (definition) => definition }\n"

DRIVER = """\
import { readFileSync, writeFileSync } from "node:fs"
import definition from "./plugin.js"

const scenario = JSON.parse(readFileSync(0, "utf8"))
const realSetTimeout = globalThis.setTimeout
globalThis.setTimeout = (callback, delay, ...args) =>
  realSetTimeout(callback, delay / scenario.clockSpeed, ...args)
const callbacks = []
const registration = { dispose: async () => {} }
const cleanup = await definition.setup({
  location: { directory: scenario.directory },
  event: { subscribe: async function* () {} },
  tool: {
    hook: async (name, callback) => {
      if (name === "execute.after") callbacks.push(callback)
      return registration
    },
  },
})
const outcomes = []
for (const event of scenario.events) {
  let threw = null
  try {
    for (const callback of callbacks) await callback(event)
  } catch (error) {
    threw = String(error)
  }
  outcomes.push({ event, threw })
}
if (typeof cleanup === "function") await cleanup()
writeFileSync(scenario.report, JSON.stringify({ registered: callbacks.length, outcomes }))
"""


def _is_object(value: object) -> TypeGuard[dict[str, object]]:
    return isinstance(value, dict)


def _is_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _object(value: object) -> dict[str, object]:
    assert _is_object(value), value
    return value


def _list(value: object) -> list[object]:
    assert _is_list(value), value
    return value


def _text(value: object) -> str:
    assert isinstance(value, str), value
    return value


def _load(path: Path) -> dict[str, object]:
    value: object = json.loads(path.read_text(encoding="utf-8"))
    return _object(value)


def _env(tmp_path: Path, *path_prefix: Path) -> dict[str, str]:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env = dict(os.environ)
    env["HOME"] = str(home)
    env.pop("XDG_CONFIG_HOME", None)
    env["ORCHESTRA_INSTALL_SOURCE"] = str(REPO_ROOT)
    env["PYTHONPATH"] = os.pathsep.join([str(REPO_ROOT), env.get("PYTHONPATH", "")]).strip(
        os.pathsep
    )
    env["PATH"] = os.pathsep.join([*(str(p) for p in path_prefix), env["PATH"]])
    return env


def _install(tmp_path: Path, host: str, *extra: str) -> Path:
    project = tmp_path / "project"
    project.mkdir(exist_ok=True)
    env = _env(tmp_path)
    mode = () if "--uninstall" in extra else ("--copy",)
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "orchestra.cli",
            "install",
            "--only",
            host,
            "--home",
            env["HOME"],
            *mode,
            *extra,
        ],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return Path(env["HOME"]) / f".{host}"


def _claude_edit_groups(settings: dict[str, object]) -> list[dict[str, object]]:
    hooks = _object(settings.get("hooks", {}))
    groups = [_object(group) for group in _list(hooks.get("PostToolUse", []))]
    return [
        group
        for group in groups
        if any(_object(h).get("command") == CLAUDE_COMMAND for h in _list(group["hooks"]))
    ]


def _cursor_edit_entries(document: dict[str, object]) -> list[dict[str, object]]:
    hooks = _object(document.get("hooks", {}))
    entries = [_object(entry) for entry in _list(hooks.get("postToolUse", []))]
    return [entry for entry in entries if entry.get("command") == CURSOR_COMMAND]


def test_claude_install_registers_a_bounded_post_edit_hook(tmp_path: Path) -> None:
    root = _install(tmp_path, "claude")
    groups = _claude_edit_groups(_load(root / "settings.json"))
    assert len(groups) == 1
    assert groups[0]["matcher"] == CLAUDE_MATCHER
    hooks = [_object(h) for h in _list(groups[0]["hooks"])]
    assert [(h["type"], h["command"]) for h in hooks] == [("command", CLAUDE_COMMAND)]
    timeout = hooks[0]["timeout"]
    assert isinstance(timeout, int)
    assert timeout > 0


def test_cursor_install_registers_a_post_write_hook(tmp_path: Path) -> None:
    root = _install(tmp_path, "cursor")
    entries = _cursor_edit_entries(_load(root / "hooks.json"))
    assert len(entries) == 1
    assert entries[0]["matcher"] == CURSOR_MATCHER


def test_claude_edit_hook_install_and_uninstall_keep_user_hooks(tmp_path: Path) -> None:
    settings = tmp_path / "home" / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True)
    original = {
        "hooks": {
            "PostToolUse": [
                {
                    "matcher": CLAUDE_MATCHER,
                    "hooks": [{"type": "command", "command": USER_COMMAND}],
                }
            ]
        }
    }
    settings.write_text(json.dumps(original), encoding="utf-8")

    _install(tmp_path, "claude")
    _install(tmp_path, "claude")
    installed = _load(settings)
    assert len(_claude_edit_groups(installed)) == 1
    post = _list(_object(installed["hooks"])["PostToolUse"])
    assert post[0] == original["hooks"]["PostToolUse"][0]
    assert len(post) == 2

    _install(tmp_path, "claude", "--uninstall")
    assert _load(settings) == original


def test_cursor_edit_hook_install_and_uninstall_keep_user_hooks(tmp_path: Path) -> None:
    hooks = tmp_path / "home" / ".cursor" / "hooks.json"
    hooks.parent.mkdir(parents=True)
    original = {
        "version": 1,
        "hooks": {"postToolUse": [{"command": USER_COMMAND, "matcher": CURSOR_MATCHER}]},
    }
    hooks.write_text(json.dumps(original), encoding="utf-8")

    _install(tmp_path, "cursor")
    _install(tmp_path, "cursor")
    installed = _load(hooks)
    assert len(_cursor_edit_entries(installed)) == 1
    post = _list(_object(installed["hooks"])["postToolUse"])
    assert post[0] == original["hooks"]["postToolUse"][0]
    assert len(post) == 2

    _install(tmp_path, "cursor", "--uninstall")
    assert _load(hooks) == original


def _orchestra_shim(tmp_path: Path) -> Path:
    bin_dir = tmp_path / "real-bin"
    bin_dir.mkdir()
    shim = bin_dir / "orchestra"
    shim.write_text(f'#!/bin/sh\nexec "{sys.executable}" -m orchestra.cli "$@"\n', encoding="utf-8")
    shim.chmod(0o755)
    return bin_dir


def _broken_repo(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / "orchestra.toml").write_text(FAILING_EDIT_CONFIG, encoding="utf-8")
    edited = root / "a.py"
    edited.write_text("x = 1\n", encoding="utf-8")
    return root, edited


@pytest.mark.parametrize("host", ["claude", "cursor"])
def test_installed_edit_command_reports_a_failing_check(tmp_path: Path, host: str) -> None:
    installed = _install(tmp_path, host)
    root, edited = _broken_repo(tmp_path)
    if host == "claude":
        groups = _claude_edit_groups(_load(installed / "settings.json"))
        assert groups, "no edit hook installed"
        command = _text(_object(_list(groups[0]["hooks"])[0])["command"])
        payload = {"cwd": str(root), "tool_input": {"file_path": str(edited)}}
    else:
        entries = _cursor_edit_entries(_load(installed / "hooks.json"))
        assert entries, "no edit hook installed"
        command = _text(entries[0]["command"])
        payload = {"workspace_roots": [str(root)], "tool_input": {"file_path": str(edited)}}

    proc = subprocess.run(
        ["sh", "-c", command],
        input=json.dumps(payload),
        cwd=root,
        env=_env(tmp_path, _orchestra_shim(tmp_path)),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "boom-detail" in proc.stdout


@dataclass(frozen=True)
class Outcome:
    event: dict[str, object]
    threw: object


@dataclass(frozen=True)
class PluginRun:
    registered: object
    outcomes: list[Outcome]
    calls: list[dict[str, object]]

    @property
    def result(self) -> dict[str, object]:
        return _object(self.outcomes[0].event["result"])


@dataclass(frozen=True)
class Host:
    tmp_path: Path

    @property
    def directory(self) -> Path:
        path = self.tmp_path / "workspace"
        path.mkdir(exist_ok=True)
        return path

    def run(
        self,
        *events: Mapping[str, object],
        mode: str = "feedback",
        plugin: Path = PLUGIN_SOURCE,
        orchestra_bin: Path | None = None,
        directory: Path | None = None,
        clock_speed: int = 1,
    ) -> PluginRun:
        node = shutil.which("node")
        assert node is not None, "node is required to test the OpenCode plugin"
        sandbox = self.tmp_path / "sandbox"
        stub = sandbox / "node_modules" / "@opencode" / "plugin"
        stub.mkdir(parents=True, exist_ok=True)
        (stub / "package.json").write_text(
            json.dumps({"name": "@opencode/plugin", "type": "module", "exports": "./index.js"}),
            encoding="utf-8",
        )
        (stub / "index.js").write_text(PLUGIN_STUB, encoding="utf-8")
        (sandbox / "package.json").write_text(json.dumps({"type": "module"}), encoding="utf-8")
        (sandbox / "driver.js").write_text(DRIVER, encoding="utf-8")
        shutil.copyfile(plugin, sandbox / "plugin.js")

        bin_dir = orchestra_bin if orchestra_bin is not None else self._fake_bin(mode)
        log = self.tmp_path / "calls.jsonl"
        report = self.tmp_path / "report.json"
        env = _env(self.tmp_path)
        env["PATH"] = (
            str(bin_dir)
            if mode == "missing"
            else os.pathsep.join([str(bin_dir), os.environ["PATH"]])
        )
        env["FAKE_ORCHESTRA_MODE"] = mode
        env["FAKE_ORCHESTRA_LOG"] = str(log)
        where = directory if directory is not None else self.directory
        proc = subprocess.run(
            [node, str(sandbox / "driver.js")],
            input=json.dumps(
                {
                    "directory": str(where),
                    "events": list(events),
                    "report": str(report),
                    "clockSpeed": clock_speed,
                }
            ),
            cwd=sandbox,
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=90,
        )
        assert proc.returncode == 0, proc.stderr
        data = _load(report)
        outcomes = [
            Outcome(event=_object(item["event"]), threw=item["threw"])
            for item in (_object(raw) for raw in _list(data["outcomes"]))
        ]
        lines = log.read_text(encoding="utf-8").splitlines() if log.is_file() else []
        calls = [_object(json.loads(line)) for line in lines]
        return PluginRun(registered=data["registered"], outcomes=outcomes, calls=calls)

    def _fake_bin(self, mode: str) -> Path:
        bin_dir = self.tmp_path / "fake-bin"
        bin_dir.mkdir(exist_ok=True)
        if mode != "missing":
            fake = bin_dir / "orchestra"
            fake.write_text(f"#!{sys.executable}\n{FAKE_ORCHESTRA}", encoding="utf-8")
            fake.chmod(0o755)
        return bin_dir


@pytest.fixture
def host(tmp_path: Path) -> Host:
    return Host(tmp_path)


def _event(
    tool: str, tool_input: object, result: Mapping[str, object] | None = None
) -> dict[str, object]:
    return {
        "tool": tool,
        "sessionID": "ses_1",
        "agent": "build",
        "messageID": "msg_1",
        "id": "call_1",
        "input": tool_input,
        "status": "completed",
        "result": dict(result) if result is not None else {"content": "done"},
    }


def _edit_event(path: str = "src/a.py", **result: object) -> dict[str, object]:
    return _event(
        "edit",
        {"path": path, "oldString": "a", "newString": "b"},
        result
        or {
            "output": {"files": [], "replacements": 1},
            "content": f"Edited {path} (1 replacement)",
            "metadata": {"files": []},
        },
    )


def _patch_event(*applied: tuple[str, str]) -> dict[str, object]:
    return _event(
        "patch",
        {"patchText": "*** Begin Patch\n*** End Patch"},
        {
            "output": {
                "applied": [
                    {"type": kind, "resource": Path(target).name, "target": target}
                    for kind, target in applied
                ],
                "files": [],
            },
            "content": "Success. Updated the following files:",
        },
    )


def _visible(result: dict[str, object]) -> str:
    content = result.get("content")
    if isinstance(content, str):
        return content
    if _is_list(content) and content:
        parts = [_object(part) for part in content]
        return "\n".join(_text(part["text"]) for part in parts if part["type"] == "text")
    return json.dumps(result.get("output"))


def _stdins(run: PluginRun) -> list[object]:
    assert [call["argv"] for call in run.calls] == [["hook-edit", "--opencode"]] * len(run.calls)
    return [call["stdin"] for call in run.calls]


@pytest.mark.parametrize(
    ("tool", "tool_input", "original"),
    [
        ("edit", {"path": "src/a.py", "oldString": "a", "newString": "b"}, "Edited src/a.py"),
        ("write", {"path": "/elsewhere/b.py", "content": "x"}, "Wrote file successfully: b.py"),
    ],
)
def test_opencode_edit_tools_append_feedback_to_the_result(
    host: Host, tool: str, tool_input: dict[str, str], original: str
) -> None:
    result = {"output": {"kept": True}, "content": original, "metadata": {"kept": 1}}
    run = host.run(_event(tool, tool_input, result))
    assert run.registered == 1
    assert _stdins(run) == [{"cwd": str(host.directory), "file": tool_input["path"]}]
    assert run.outcomes[0].threw is None
    visible = _visible(run.result)
    assert visible.startswith(original)
    assert f"orchestra edit checks did not pass: {tool_input['path']}" in visible
    assert run.result["output"] == result["output"]
    assert run.result["metadata"] == result["metadata"]


def test_opencode_feedback_keeps_structured_content_parts(host: Host) -> None:
    parts = [
        {"type": "text", "text": "Edited src/a.py"},
        {"type": "file", "uri": "data:text/plain;base64,eA==", "mime": "text/plain"},
    ]
    run = host.run(_edit_event(content=parts))
    assert run.registered == 1
    content = _list(run.result["content"])
    assert content[:2] == parts
    assert len(content) == 3
    added = _object(content[2])
    assert added["type"] == "text"
    assert "did not pass: src/a.py" in _text(added["text"])


def test_opencode_feedback_does_not_hide_an_output_only_result(host: Host) -> None:
    run = host.run(_edit_event(output={"replacements": 7}))
    assert run.registered == 1
    visible = _visible(run.result)
    assert '"replacements"' in visible
    assert "7" in visible
    assert "did not pass: src/a.py" in visible
    assert run.result["output"] == {"replacements": 7}


def test_opencode_patch_checks_each_file_that_still_exists(host: Host) -> None:
    run = host.run(
        _patch_event(("add", "/w/new.py"), ("delete", "/w/gone.py"), ("update", "/w/moved.py"))
    )
    assert run.registered == 1
    assert sorted(_text(_object(stdin)["file"]) for stdin in _stdins(run)) == [
        "/w/moved.py",
        "/w/new.py",
    ]
    assert {_object(stdin)["cwd"] for stdin in _stdins(run)} == {str(host.directory)}
    visible = _visible(run.result)
    assert visible.startswith("Success. Updated the following files:")
    assert "did not pass: /w/new.py" in visible
    assert "did not pass: /w/moved.py" in visible
    assert "gone.py" not in visible


def test_opencode_passing_edit_leaves_the_result_unchanged(host: Host) -> None:
    event = _edit_event()
    run = host.run(event, mode="pass")
    assert run.registered == 1
    assert len(run.calls) == 1
    assert run.outcomes[0].event == event


@pytest.mark.parametrize(
    "event",
    [
        _event("read", {"path": "src/a.py"}),
        _event("shell", {"command": "touch src/a.py"}),
        _event("grep", {"path": "src", "pattern": "a"}),
        {
            **{k: v for k, v in _edit_event().items() if k != "result"},
            "status": "error",
            "error": {"message": "no match"},
        },
    ],
    ids=["read", "shell", "grep", "failed-edit"],
)
def test_opencode_runs_no_check_without_a_completed_edit(
    host: Host, event: dict[str, object]
) -> None:
    run = host.run(event)
    assert run.registered == 1
    assert run.calls == []
    assert run.outcomes[0].threw is None
    assert run.outcomes[0].event == event


@pytest.mark.parametrize("mode", ["missing", "crash"])
def test_opencode_hook_never_throws_when_orchestra_fails(host: Host, mode: str) -> None:
    event = _edit_event()
    run = host.run(event, mode=mode)
    assert run.registered == 1
    assert run.outcomes[0].threw is None
    visible = _visible(run.result)
    assert visible.startswith("Edited src/a.py (1 replacement)")
    assert "did not pass: hook-edit" in visible


def test_opencode_hook_survives_orchestra_closing_stdin_early(host: Host) -> None:
    event = _edit_event(path="a" * 1_000_000, content="done")
    run = host.run(event, mode="early-exit")
    assert run.registered == 1
    assert run.outcomes[0].threw is None
    assert run.outcomes[0].event == event


def test_opencode_hook_gives_up_on_a_hung_check_and_says_so(host: Host) -> None:
    run = host.run(
        _patch_event(("add", "/w/new.py"), ("update", "/w/other.py")),
        mode="hang",
        clock_speed=40,
    )
    assert run.registered == 1
    assert run.outcomes[0].threw is None
    assert len(run.calls) == 1
    visible = _visible(run.result)
    assert visible.startswith("Success. Updated the following files:")
    assert "did not pass: hook-edit timed out" in visible


def test_opencode_hook_interrupts_a_slow_check_so_it_can_clean_up(host: Host) -> None:
    run = host.run(_edit_event(), mode="slow", clock_speed=40)
    assert run.registered == 1
    assert "did not pass: hook-edit timed out" in _visible(run.result)
    assert (host.tmp_path / "calls.jsonl.cleaned").exists()


@pytest.mark.parametrize(
    "event",
    [
        _event("edit", None),
        _event("write", {}),
        _event("patch", {"patchText": ""}, {"content": "done"}),
    ],
    ids=["no-input", "no-path", "patch-without-output"],
)
def test_opencode_hook_never_throws_on_an_unexpected_event(
    host: Host, event: dict[str, object]
) -> None:
    run = host.run(event)
    assert run.registered == 1
    assert run.outcomes[0].threw is None
    assert _visible(run.result).startswith("done")


def test_opencode_plugin_feeds_real_edit_checks_back_to_the_model(host: Host) -> None:
    root, _ = _broken_repo(host.tmp_path)
    run = host.run(
        _edit_event(path="a.py"),
        mode="real",
        orchestra_bin=_orchestra_shim(host.tmp_path),
        directory=root,
    )
    assert run.registered == 1
    visible = _visible(run.result)
    assert "lint-broken" in visible
    assert "boom-detail" in visible


def test_opencode_install_ships_the_edit_hook_and_uninstall_keeps_user_plugins(
    host: Host,
) -> None:
    user_plugin = host.tmp_path / "home" / ".opencode" / "plugins" / "mine.js"
    user_plugin.parent.mkdir(parents=True)
    user_plugin.write_text("export default {}\n", encoding="utf-8")

    root = _install(host.tmp_path, "opencode")
    installed = root / "plugins" / "plugin.js"
    run = host.run(_edit_event(), plugin=installed)
    assert run.registered == 1
    assert len(run.calls) == 1

    _install(host.tmp_path, "opencode", "--uninstall")
    assert not installed.exists()
    assert user_plugin.read_text(encoding="utf-8") == "export default {}\n"
