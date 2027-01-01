"""The contract every `conductor.agent` adapter meets; a new adapter adds one `Spec`."""

from __future__ import annotations

import base64
import json
import os
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from orchestra.conductor.agents import (
    AgentJob,
    AgentResult,
    ErrorKind,
    ToolMode,
    load_adapter,
)
from orchestra.conductor.agents.types import JobRole
from orchestra.tools.sandbox import probe_sandbox

PROMPT = "do the task\n"

_STUB = """#!{python}
import json, os, sys, time
seen = {{"argv": sys.argv[1:], "stdin": sys.stdin.read(), "cwd": os.getcwd(),
        "job": os.environ.get("ORCHESTRA_JOB"), "nested": os.environ.get("CLAUDECODE"),
        "opencode_config": os.environ.get("OPENCODE_CONFIG_CONTENT")}}
with open({record!r}, "w") as handle:
    json.dump(seen, handle)
sys.stdout.write({stdout!r})
sys.stdout.flush()
sys.stderr.write({stderr!r})
time.sleep({sleep})
sys.exit({code})
"""


@dataclass(frozen=True)
class Output:
    stdout: str = ""
    stderr: str = ""
    code: int = 0


@dataclass(frozen=True)
class Spec:
    adapter: str
    executable: str
    success: Output
    tokens_total: int | None
    cost_usd: float | None
    failure: Callable[[str], Output]
    argv: Callable[[AgentJob], list[str]]
    stdin: str


_CLAUDE_RESULT = {
    "type": "result",
    "subtype": "success",
    "is_error": False,
    "result": "done",
    "total_cost_usd": 0.25,
    "usage": {
        "input_tokens": 1,
        "cache_creation_input_tokens": 2,
        "cache_read_input_tokens": 3,
        "output_tokens": 4,
    },
}


def _claude_failure(message: str) -> Output:
    return Output(json.dumps({**_CLAUDE_RESULT, "is_error": True, "result": message}), code=1)


def _claude_argv(job: AgentJob) -> list[str]:
    argv = ["-p", "--output-format", "stream-json", "--verbose", "--strict-mcp-config"]
    if job.model:
        argv += ["--model", job.model]
    if job.extra_dirs:
        argv += ["--add-dir", *map(str, job.extra_dirs)]
    denied = ["Bash(canon *)", "Bash(orchestra *)"]
    if job.tools == "edit":
        return [
            *argv,
            "--allowedTools",
            "Read,Edit,Write,Glob,Grep,Bash",
            "--disallowedTools",
            *denied,
        ]
    return [
        *argv,
        "--allowedTools",
        "Read,Glob,Grep,Bash",
        "--disallowedTools",
        *denied,
        "Edit",
        "Write",
        "NotebookEdit",
    ]


_CODEX_STARTED = [{"type": "thread.started", "thread_id": "t"}, {"type": "turn.started"}]
_CODEX_MESSAGE = {"type": "item.completed", "item": {"type": "agent_message", "text": "done"}}
_CODEX_COMPLETED = {
    "type": "turn.completed",
    "usage": {"input_tokens": 7, "cached_input_tokens": 5, "output_tokens": 3},
}
_CURSOR_RESULT = {"type": "result", "subtype": "success", "is_error": False, "result": "done"}


def _jsonl(*events: object) -> str:
    return "".join(f"{json.dumps(event)}\n" for event in events)


def _codex_failure(message: str) -> Output:
    return Output(
        _jsonl(
            *_CODEX_STARTED,
            {"type": "error", "message": message},
            {"type": "turn.failed", "error": {"message": message}},
        ),
        code=1,
    )


def _codex_argv(job: AgentJob) -> list[str]:
    argv = ["exec", "--json", "--ignore-user-config", "-C", str(job.cwd)]
    if job.model:
        argv += ["--model", job.model]
    for directory in job.extra_dirs:
        argv += ["--add-dir", str(directory)]
    cache = job.cwd.parent / "cache"
    return [
        *argv,
        "--sandbox",
        "workspace-write" if job.tools == "edit" else "read-only",
        "-c",
        'shell_environment_policy.set.ORCHESTRA_JOB="1"',
        "-c",
        "sandbox_workspace_write.network_access=true",
        "-c",
        f'sandbox_workspace_write.writable_roots=["{cache}"]',
        "-",
    ]


def _cursor_failure(message: str) -> Output:
    return Output(json.dumps({**_CURSOR_RESULT, "is_error": True, "result": message}))


def _cursor_argv(job: AgentJob) -> list[str]:
    argv = ["-p", "--output-format", "stream-json", "--trust"]
    if job.model:
        argv += ["--model", job.model]
    for directory in job.extra_dirs:
        argv += ["--add-dir", str(directory)]
    mode = ["--force"] if job.tools == "edit" else ["--mode", "ask"]
    return [*argv, *mode, "--", PROMPT]


_ANTIGRAVITY_RESULT = {"status": "SUCCESS", "usage": {"total_tokens": 10}}


def _antigravity_step(step_type: str, **fields: object) -> dict[str, object]:
    return {"event": "step_update", "step_update": {"step_type": step_type, **fields}}


def _antigravity_result(**fields: object) -> dict[str, object]:
    return {"event": "result", "result": {**_ANTIGRAVITY_RESULT, **fields}}


def _antigravity_read(path: str, state: str) -> dict[str, object]:
    return _antigravity_step(
        "tool",
        tool_name="read_file",
        state=state,
        tool_info={"parameters": {"Path": path}},
    )


def _antigravity_failure(message: str) -> Output:
    return Output(_jsonl(_antigravity_result(status="ERROR", error=message)), code=1)


def _antigravity_argv(job: AgentJob) -> list[str]:
    denied = ["command(canon)", "command(orchestra)"]
    if job.tools == "read-only":
        denied.append("write_file(*)")
    argv = [
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--no-server",
        "--dangerously-skip-permissions",
        "--settings",
        json.dumps({"permissions": {"deny": denied}}),
    ]
    if job.model:
        argv += ["--model", job.model]
    for directory in job.extra_dirs:
        argv += ["--add-dir", str(directory)]
    return argv


def _opencode_event(kind: str, message: str = "m", **part: object) -> dict[str, object]:
    return {"type": kind, "part": {"messageID": message, **part}}


_OPENCODE_TEXT = _opencode_event("text", text="done")
_OPENCODE_STOP = _opencode_event(
    "step_finish",
    reason="stop",
    cost=0.25,
    tokens={"input": 1, "output": 2, "reasoning": 3, "cache": {"read": 4, "write": 0}},
)


def _opencode_failure(message: str) -> Output:
    return Output(_jsonl({"type": "error", "error": {"message": message}}), code=1)


def _opencode_argv(job: AgentJob) -> list[str]:
    model = ["--model", job.model] if job.model else []
    return ["run", "--standalone", "--format", "json", "--auto", *model]


SPECS = (
    Spec(
        adapter="claude-cli",
        executable="claude",
        success=Output(json.dumps(_CLAUDE_RESULT)),
        tokens_total=10,
        cost_usd=0.25,
        failure=_claude_failure,
        argv=_claude_argv,
        stdin=PROMPT,
    ),
    Spec(
        adapter="codex",
        executable="codex",
        success=Output(_jsonl(*_CODEX_STARTED, _CODEX_MESSAGE, _CODEX_COMPLETED)),
        tokens_total=10,
        cost_usd=None,
        failure=_codex_failure,
        argv=_codex_argv,
        stdin=PROMPT,
    ),
    Spec(
        adapter="cursor",
        executable="cursor-agent",
        success=Output(json.dumps(_CURSOR_RESULT)),
        tokens_total=None,
        cost_usd=None,
        failure=_cursor_failure,
        argv=_cursor_argv,
        stdin="",
    ),
    Spec(
        adapter="antigravity",
        executable="agy",
        success=Output(
            _jsonl(
                _antigravity_step("agent_response", text_delta="do"),
                _antigravity_step("agent_response", text_delta="ne\n"),
                _antigravity_result(),
            )
        ),
        tokens_total=10,
        cost_usd=None,
        failure=_antigravity_failure,
        argv=_antigravity_argv,
        stdin=json.dumps({"event": "user", "message": {"content": PROMPT}}) + "\n",
    ),
    Spec(
        adapter="opencode",
        executable="opencode",
        success=Output(_jsonl(_OPENCODE_TEXT, _OPENCODE_STOP)),
        tokens_total=10,
        cost_usd=0.25,
        failure=_opencode_failure,
        argv=_opencode_argv,
        stdin=PROMPT,
    ),
)


@dataclass
class Stub:
    spec: Spec
    root: Path

    def install(self, output: Output, sleep: float = 0) -> None:
        script = self.root / "bin" / self.spec.executable
        script.write_text(
            _STUB.format(
                python=sys.executable,
                record=str(self.root / "seen.json"),
                stdout=output.stdout,
                stderr=output.stderr,
                code=output.code,
                sleep=sleep,
            )
        )
        script.chmod(0o755)

    def job(
        self,
        tools: ToolMode = "edit",
        model: str | None = None,
        timeout_s: int = 30,
        extra_dirs: tuple[Path, ...] = (),
    ) -> AgentJob:
        return AgentJob(
            role="build" if tools == "edit" else "review",
            prompt_file=self.root / "prompt.md",
            cwd=self.root / "tree",
            extra_dirs=extra_dirs,
            allowed_paths=("**",) if tools == "edit" else (),
            tools=tools,
            model=model,
            timeout_s=timeout_s,
            transcript_file=self.root / "job.transcript",
        )

    def run(self, job: AgentJob) -> AgentResult:
        return load_adapter(self.spec.adapter).run(job)

    def seen(self) -> dict[str, object]:
        return json.loads((self.root / "seen.json").read_text())


CLAUDE_ONLY = pytest.mark.parametrize("stub", [SPECS[0]], indirect=True, ids=["claude-cli"])
CODEX_ONLY = pytest.mark.parametrize("stub", [SPECS[1]], indirect=True, ids=["codex"])
CURSOR_ONLY = pytest.mark.parametrize("stub", [SPECS[2]], indirect=True, ids=["cursor"])
ANTIGRAVITY_ONLY = pytest.mark.parametrize("stub", [SPECS[3]], indirect=True, ids=["antigravity"])
OPENCODE_ONLY = pytest.mark.parametrize("stub", [SPECS[4]], indirect=True, ids=["opencode"])


@pytest.fixture(params=SPECS, ids=lambda spec: spec.adapter)
def stub(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Stub:
    (tmp_path / "bin").mkdir()
    (tmp_path / "tree").mkdir()
    (tmp_path / "prompt.md").write_text(PROMPT)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return Stub(request.param, tmp_path)


def test_a_success_reports_the_text_usage_runner_and_transcript(stub: Stub) -> None:
    stub.install(stub.spec.success)

    result = stub.run(stub.job(model="some-model"))

    assert (result.status, result.error_kind, result.final_text) == ("ok", "none", "done")
    assert (result.tokens_total, result.cost_usd) == (stub.spec.tokens_total, stub.spec.cost_usd)
    assert (result.runner, result.model) == (stub.spec.adapter, "some-model")
    assert result.files_changed == []
    assert result.duration_s > 0
    assert result.transcript is not None
    assert result.transcript.read_text() == stub.spec.success.stdout


@pytest.mark.parametrize("model", [None, "some-model"])
@pytest.mark.parametrize("tools", ["read-only", "edit"])
def test_the_command_follows_the_tool_mode_and_model(
    stub: Stub, tools: ToolMode, model: str | None
) -> None:
    stub.install(stub.spec.success)
    job = stub.job(tools, model)

    stub.run(job)

    seen = stub.seen()
    assert seen["argv"] == stub.spec.argv(job)
    assert seen["stdin"] == stub.spec.stdin
    assert seen["cwd"] == str(job.cwd)
    assert seen["job"] == "1"


def test_a_job_can_reach_the_other_directories_it_names(stub: Stub, tmp_path: Path) -> None:
    stub.install(stub.spec.success)
    job = stub.job(extra_dirs=(tmp_path / "one", tmp_path / "two"))

    stub.run(job)

    assert stub.seen()["argv"] == stub.spec.argv(job)


@pytest.mark.parametrize(
    ("message", "kind"),
    [
        ("the tests still fail", "none"),
        ("API Error: 429 too many requests", "rate_limit"),
        ("Claude AI usage limit reached", "rate_limit"),
        ("You exceeded your current quota", "rate_limit"),
        ("overloaded_error", "rate_limit"),
        ("rate_limit_error", "rate_limit"),
        ("authentication_error", "auth"),
        ("Not logged in. Please run /login", "auth"),
        ("Invalid API key", "auth"),
        ("API Error: 401", "auth"),
    ],
)
def test_a_reported_failure_is_named_by_its_message(
    stub: Stub, message: str, kind: ErrorKind
) -> None:
    stub.install(stub.spec.failure(message))

    result = stub.run(stub.job())

    assert (result.status, result.error_kind, result.final_text) == ("error", kind, message)


@pytest.mark.parametrize(
    ("output", "kind"),
    [
        (Output("not json"), "output"),
        (Output('{"type": "system"}'), "output"),
        (Output("not json", code=2), "crash"),
        (Output(stderr="429 rate limit", code=1), "rate_limit"),
        (Output(stderr="please log in", code=1), "auth"),
    ],
)
def test_output_without_a_result_is_a_runner_fault(
    stub: Stub, output: Output, kind: ErrorKind
) -> None:
    stub.install(output)

    result = stub.run(stub.job())

    assert (result.status, result.error_kind) == ("error", kind)
    assert f"code {output.code} and no result" in result.final_text
    assert result.transcript is not None
    assert result.transcript.read_text() == output.stdout + output.stderr


def test_a_success_report_with_a_failing_exit_is_a_crash_that_keeps_its_usage(
    stub: Stub,
) -> None:
    stub.install(Output(stub.spec.success.stdout, "boom", 3))

    result = stub.run(stub.job())

    assert (result.status, result.error_kind) == ("error", "crash")
    assert "code 3: boom" in result.final_text
    assert result.tokens_total == stub.spec.tokens_total


def test_a_missing_executable_is_a_crash(stub: Stub, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(stub.root / "bin"))

    result = stub.run(stub.job())

    assert (result.status, result.error_kind, result.transcript) == ("error", "crash", None)
    assert f"cannot run {stub.spec.executable}" in result.final_text


def test_a_job_that_outruns_its_timeout_keeps_its_partial_output(stub: Stub) -> None:
    stub.install(Output("partial"), sleep=30)

    result = stub.run(stub.job(timeout_s=2))

    assert (result.status, result.error_kind) == ("timeout", "crash")
    assert "timed out after 2s" in result.final_text
    assert result.transcript is not None
    assert result.transcript.read_text() == "partial"


@CLAUDE_ONLY
@pytest.mark.parametrize("code", [0, 1])
@pytest.mark.parametrize(
    "message",
    [
        "You've hit your 5-hour limit · resets 5:50pm (America/Los_Angeles)",
        "You've hit your weekly limit · resets 5:50pm (America/Los_Angeles)",
        "You've hit your session limit",
        "You've hit your Opus limit",
        "You've hit your Sonnet limit",
        "You've hit your limit",
        "You've hit your monthly spend limit",
        "You've hit your channel's monthly spend limit.",
        "You've reached your Fable limit for this week.",
        "You've hit your fast limit",
        "You're out of usage credits",
        "You\u2019ve hit your 5-hour limit",
        "You\u2019re out of usage credits",
    ],
    ids=[
        "5-hour",
        "weekly",
        "session",
        "opus",
        "sonnet",
        "unnamed",
        "monthly-spend",
        "channel-spend",
        "fable",
        "fast",
        "usage-credits",
        "curly-5-hour",
        "curly-usage-credits",
    ],
)
def test_claude_names_a_plan_limit_as_a_rate_limit(stub: Stub, message: str, code: int) -> None:
    stub.install(Output(stub.spec.failure(message).stdout, code=code))

    result = stub.run(stub.job())

    assert (result.status, result.error_kind, result.final_text) == ("error", "rate_limit", message)


@CLAUDE_ONLY
@pytest.mark.parametrize("code", [0, 1])
def test_claude_names_a_plan_limit_printed_without_a_result(stub: Stub, code: int) -> None:
    stub.install(Output(stderr="You've hit your 5-hour limit · resets 5:50pm", code=code))

    result = stub.run(stub.job())

    assert (result.status, result.error_kind) == ("error", "rate_limit")


@CLAUDE_ONLY
@pytest.mark.parametrize(
    "message",
    [
        "the test ran past the 45 s limit",
        "the file is over the line limit",
        "I reached the limit of 100 files",
        "You've hit your limit of 100 files",
        "You've hit your line limit",
        "the session limit test still fails",
        "the weekly limit field is missing",
    ],
)
def test_claude_keeps_other_limits_as_a_model_failure(stub: Stub, message: str) -> None:
    stub.install(stub.spec.failure(message))

    result = stub.run(stub.job())

    assert (result.status, result.error_kind) == ("error", "none")


@CLAUDE_ONLY
def test_claude_reads_the_result_from_a_message_list(stub: Stub) -> None:
    stub.install(Output(json.dumps([{"type": "system"}, _CLAUDE_RESULT])))

    assert stub.run(stub.job()).final_text == "done"


@CLAUDE_ONLY
def test_claude_does_not_inherit_the_parent_session(stub: Stub) -> None:
    stub.install(stub.spec.success)

    stub.run(stub.job())

    assert stub.seen()["nested"] is None


@CODEX_ONLY
def test_codex_recovers_from_an_error_that_the_turn_outlives(stub: Stub) -> None:
    stub.install(
        Output(
            _jsonl(
                *_CODEX_STARTED,
                {"type": "error", "message": "Reconnecting... 2/5"},
                {"type": "item.completed", "item": {"type": "error", "message": "fallback"}},
                {"type": "item.completed", "item": {"type": "agent_message", "text": "first"}},
                _CODEX_MESSAGE,
                _CODEX_COMPLETED,
            )
        )
    )

    result = stub.run(stub.job())

    assert (result.status, result.final_text) == ("ok", "done")


@CODEX_ONLY
def test_codex_reports_an_error_event_that_no_turn_outlives(stub: Stub) -> None:
    stub.install(Output(_jsonl(*_CODEX_STARTED, {"type": "error", "message": "401"}), code=1))

    result = stub.run(stub.job())

    assert (result.status, result.error_kind, result.final_text) == ("error", "auth", "401")


@CURSOR_ONLY
@pytest.mark.parametrize(("size", "inline"), [(100_000, True), (100_001, False)])
def test_cursor_points_at_a_prompt_too_long_for_an_argument(
    stub: Stub, size: int, inline: bool
) -> None:
    stub.install(stub.spec.success)
    job = stub.job()
    prompt = "x" * size
    job.prompt_file.write_text(prompt)

    stub.run(job)

    argv = stub.seen()["argv"]
    assert isinstance(argv, list)
    if inline:
        assert argv[-1] == prompt
        assert "--add-dir" not in argv
    else:
        assert argv[-1] == f"Read the file {job.prompt_file} and follow the instructions in it."
        assert argv[argv.index("--add-dir") + 1] == str(job.prompt_file.parent)


def test_a_sandboxed_job_blocks_writes_outside_its_assigned_roots(
    stub: Stub, tmp_path: Path
) -> None:
    probe = probe_sandbox()
    if not probe.available:
        pytest.skip(probe.reason)
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    report_dir = tmp_path / "report"
    report_dir.mkdir()
    script = stub.root / "bin" / stub.spec.executable
    script.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "from pathlib import Path\n"
        f"outside = Path({str(outside_dir)!r})\n"
        "def try_write(path):\n"
        "    try:\n"
        "        path.write_text('x')\n"
        "        return 'written'\n"
        "    except PermissionError:\n"
        "        return 'blocked'\n"
        "seen = {\n"
        "    'argv': sys.argv[1:],\n"
        "    'git_locks': os.environ.get('GIT_OPTIONAL_LOCKS'),\n"
        "    'tmpdir': os.environ.get('TMPDIR'),\n"
        "    'outside': try_write(outside / 'stray.txt'),\n"
        "    'cwd_write': try_write(Path.cwd() / 'owned.txt'),\n"
        "}\n"
        f"Path({str(report_dir / 'seen.json')!r}).write_text(json.dumps(seen))\n"
        f"sys.stdout.write({stub.spec.success.stdout!r})\n"
    )
    script.chmod(0o755)

    edit_job = AgentJob(
        role="build",
        prompt_file=stub.root / "prompt.md",
        cwd=stub.root / "tree",
        extra_dirs=(),
        allowed_paths=("**",),
        tools="edit",
        model=None,
        timeout_s=30,
        transcript_file=stub.root / "edit.transcript",
        sandbox=True,
        sandbox_writable_paths=(report_dir,),
    )
    assert stub.run(edit_job).status == "ok"
    edit_seen = json.loads((report_dir / "seen.json").read_text())
    assert edit_seen["git_locks"] == "0"
    assert edit_seen["outside"] == "blocked"
    assert edit_seen["cwd_write"] == "written"
    if stub.spec.adapter == "codex":
        assert "danger-full-access" in edit_seen["argv"]
    if stub.spec.adapter == "cursor":
        assert "--sandbox" in edit_seen["argv"]
        assert edit_seen["argv"][edit_seen["argv"].index("--sandbox") + 1] == "disabled"

    ro_job = AgentJob(
        role="review",
        prompt_file=stub.root / "prompt.md",
        cwd=stub.root / "tree",
        extra_dirs=(),
        allowed_paths=(),
        tools="read-only",
        model=None,
        timeout_s=30,
        transcript_file=stub.root / "ro.transcript",
        sandbox=True,
        sandbox_writable_paths=(report_dir,),
    )
    assert stub.run(ro_job).status == "ok"
    ro_seen = json.loads((report_dir / "seen.json").read_text())
    assert ro_seen["outside"] == "blocked"
    assert ro_seen["cwd_write"] == "blocked"


def test_a_missing_executable_under_sandbox_is_a_crash(
    stub: Stub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(stub.root / "bin"))
    job = AgentJob(
        role="build",
        prompt_file=stub.root / "prompt.md",
        cwd=stub.root / "tree",
        extra_dirs=(),
        allowed_paths=("**",),
        tools="edit",
        model=None,
        timeout_s=30,
        transcript_file=stub.root / "job.transcript",
        sandbox=True,
    )

    result = stub.run(job)

    assert (result.status, result.error_kind, result.transcript) == ("error", "crash", None)
    assert f"cannot run {stub.spec.executable}" in result.final_text


@CLAUDE_ONLY
@pytest.mark.parametrize("refresh_mode", ["in_place", "atomic_rename"])
def test_claude_sandbox_carries_settings_and_persists_oauth_refresh(
    stub: Stub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, refresh_mode: str
) -> None:
    probe = probe_sandbox()
    if not probe.available:
        pytest.skip(probe.reason)
    fake_home = tmp_path / "home"
    claude_dir = fake_home / ".claude"
    claude_dir.mkdir(parents=True)
    creds = claude_dir / ".credentials.json"
    creds.write_text('{"token":"old"}')
    creds.chmod(0o600)
    (claude_dir / "settings.json").write_text('{"theme":"dark"}')
    (claude_dir / "settings.local.json").write_text('{"local":true}')
    (claude_dir / "CLAUDE.md").write_text("# user instructions\n")
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    report_dir = tmp_path / "report"
    report_dir.mkdir()
    script = stub.root / "bin" / stub.spec.executable
    script.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "from pathlib import Path\n"
        "cfg = Path(os.environ['CLAUDE_CONFIG_DIR'])\n"
        "def try_write(path):\n"
        "    try:\n"
        "        path.write_text('mutated')\n"
        "        return 'written'\n"
        "    except PermissionError:\n"
        "        return 'blocked'\n"
        f"if {refresh_mode!r} == 'in_place':\n"
        "    (cfg / '.credentials.json').write_text('{\"token\":\"refreshed-in-place\"}')\n"
        "else:\n"
        "    tmp = cfg / '.credentials.json.tmp'\n"
        '    tmp.write_text(\'{"token":"refreshed-atomic"}\')\n'
        "    os.replace(tmp, cfg / '.credentials.json')\n"
        "seen = {\n"
        "    'settings': (cfg / 'settings.json').read_text(),\n"
        "    'local': (cfg / 'settings.local.json').read_text(),\n"
        "    'claude_md': (cfg / 'CLAUDE.md').read_text(),\n"
        "    'settings_write': try_write(cfg / 'settings.json'),\n"
        f"    'claude_dir_write': try_write(Path({str(claude_dir / 'stray.txt')!r})),\n"
        "}\n"
        f"Path({str(report_dir / 'seen.json')!r}).write_text(json.dumps(seen))\n"
        f"sys.stdout.write({stub.spec.success.stdout!r})\n"
    )
    script.chmod(0o755)

    job = AgentJob(
        role="build",
        prompt_file=stub.root / "prompt.md",
        cwd=stub.root / "tree",
        extra_dirs=(),
        allowed_paths=("**",),
        tools="edit",
        model=None,
        timeout_s=30,
        transcript_file=stub.root / "job.transcript",
        sandbox=True,
        sandbox_writable_paths=(report_dir,),
    )
    assert stub.run(job).status == "ok"

    seen = json.loads((report_dir / "seen.json").read_text())
    assert seen["settings"] == '{"theme":"dark"}'
    assert seen["local"] == '{"local":true}'
    assert seen["claude_md"] == "# user instructions\n"
    assert seen["settings_write"] == "blocked"
    assert seen["claude_dir_write"] == "blocked"
    expected = (
        '{"token":"refreshed-in-place"}'
        if refresh_mode == "in_place"
        else '{"token":"refreshed-atomic"}'
    )
    assert creds.read_text() == expected
    assert creds.stat().st_mode & 0o777 == 0o600


@CLAUDE_ONLY
def test_claude_sandbox_context_handles_api_key_and_keychain_fallback(
    stub: Stub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = tmp_path / "home"
    claude_dir = fake_home / ".claude"
    claude_dir.mkdir(parents=True)
    (claude_dir / "settings.json").write_text("{}")
    claude_json = fake_home / ".claude.json"
    claude_json.write_text("{}")
    monkeypatch.setenv("HOME", str(fake_home))

    from orchestra.conductor.agents.claude_cli import ClaudeCliAdapter

    adapter = ClaudeCliAdapter()
    job = stub.job()

    api_scratch = tmp_path / "api-scratch"
    api_scratch.mkdir()
    with adapter.sandbox_context(job, api_scratch, {"ANTHROPIC_API_KEY": "sk-test"}) as (
        writable,
        env,
    ):
        assert writable == ()
        cfg = Path(env["CLAUDE_CONFIG_DIR"])
        assert cfg == api_scratch / "claude"
        assert (cfg / "settings.json").is_symlink()

    keychain_scratch = tmp_path / "keychain-scratch"
    keychain_scratch.mkdir()
    with adapter.sandbox_context(job, keychain_scratch, {}) as (writable, env):
        assert env == {}
        assert set(writable) == {claude_dir, claude_json}


def _stream(*events: object) -> str:
    return "".join(f"{json.dumps(event)}\n" for event in events)


@CLAUDE_ONLY
def test_claude_review_records_read_paths_and_ignores_bash(stub: Stub) -> None:
    stub.install(
        Output(
            _stream(
                {
                    "type": "assistant",
                    "message": {
                        "content": [
                            {
                                "type": "tool_use",
                                "id": "read-after",
                                "name": "Read",
                                "input": {"file_path": ".suite/capture-head/ui-390.png"},
                            },
                            {
                                "type": "tool_use",
                                "id": "read-before",
                                "name": "Read",
                                "input": {"file_path": ".suite/capture-base/ui-390.png"},
                            },
                            {
                                "type": "tool_use",
                                "name": "Bash",
                                "input": {"command": "cat .suite/capture-base/ui-390.png"},
                            },
                        ]
                    },
                },
                {
                    "type": "user",
                    "message": {
                        "content": [
                            {"type": "tool_result", "tool_use_id": "read-after"},
                            {
                                "type": "tool_result",
                                "tool_use_id": "read-before",
                                "is_error": True,
                            },
                        ]
                    },
                },
                _CLAUDE_RESULT,
            )
        )
    )

    result = stub.run(stub.job("read-only"))

    assert result.opened_paths == [".suite/capture-head/ui-390.png"]
    assert result.final_text == "done"


@CURSOR_ONLY
def test_cursor_review_records_read_tool_paths(stub: Stub) -> None:
    stub.install(
        Output(
            _stream(
                {
                    "type": "tool_call",
                    "subtype": "completed",
                    "tool_call": {
                        "readToolCall": {
                            "args": {"path": ".suite/capture-head/ui-390.png"},
                            "result": {"success": {}},
                        }
                    },
                },
                {
                    "type": "tool_call",
                    "subtype": "started",
                    "tool_call": {
                        "readToolCall": {"args": {"path": ".suite/capture-base/ui-390.png"}}
                    },
                },
                {
                    "type": "tool_call",
                    "subtype": "started",
                    "tool_call": {
                        "shellToolCall": {"args": {"command": "cat .suite/capture-base/ui-390.png"}}
                    },
                },
                _CURSOR_RESULT,
            )
        )
    )

    result = stub.run(stub.job("read-only"))

    assert result.opened_paths == [".suite/capture-head/ui-390.png"]
    assert result.final_text == "done"


@CURSOR_ONLY
@pytest.mark.parametrize("role", ["review", "plan"])
def test_cursor_returns_the_answer_after_the_last_tool_call(stub: Stub, role: JobRole) -> None:
    def said(text: str) -> dict[str, object]:
        return {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}

    stub.install(
        Output(
            _stream(
                said("I'll open the image."),
                {"type": "tool_call", "subtype": "completed", "tool_call": {}},
                said("review: pass"),
                {**_CURSOR_RESULT, "result": "I'll open the image.review: pass"},
            )
        )
    )

    assert stub.run(replace(stub.job("read-only"), role=role)).final_text == "review: pass"


def _codex_item(item: dict[str, object]) -> dict[str, object]:
    return {"type": "event_msg", "payload": {"type": "item_completed", "item": item}}


def _codex_view(path: Path) -> dict[str, object]:
    return _codex_item({"type": "ImageView", "path": path.as_uri()})


def _codex_output(*images: Path) -> dict[str, object]:
    shown = [
        {
            "type": "input_image",
            "image_url": "data:image/png;base64," + base64.b64encode(image.read_bytes()).decode(),
        }
        for image in images
    ]
    return {
        "type": "response_item",
        "payload": {
            "type": "custom_tool_call_output",
            "call_id": "call-1",
            "output": [{"type": "input_text", "text": "Script completed\n"}, *shown],
        },
    }


@CODEX_ONLY
def test_codex_records_view_image_paths_and_ignores_shell(
    stub: Stub, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = stub.root / "codex"
    monkeypatch.setenv("CODEX_HOME", str(home))
    sessions = home / "sessions" / "2026" / "12" / "28"
    sessions.mkdir(parents=True)
    images = stub.root / "tree" / "capture dir"
    images.mkdir()
    after, before, hidden, child, shell = (
        images / f"{name}.png" for name in ("after", "before", "hidden", "child", "shell")
    )
    for image in (after, before, hidden, child, shell):
        image.write_bytes(image.name.encode())
    (sessions / "rollout-2026-12-28T12-00-00-t.jsonl").write_text(
        _jsonl(
            {
                "type": "response_item",
                "payload": {
                    "type": "custom_tool_call",
                    "name": "exec",
                    "call_id": "call-1",
                    "input": "// screens\nawait Promise.allSettled(paths.map(view))",
                },
            },
            _codex_view(before),
            _codex_view(after),
            _codex_view(hidden),
            _codex_view(images / "gone.png"),
            _codex_item({"type": "CommandExecution", "command": ["cat", str(shell)]}),
            _codex_output(after, before, shell),
            _codex_item({"type": "SubAgentActivity", "kind": "started", "agent_thread_id": "c"}),
        ),
        encoding="utf-8",
    )
    (sessions / "rollout-2026-12-28T12-00-01-c.jsonl").write_text(
        _jsonl(_codex_view(child), _codex_output(child)), encoding="utf-8"
    )
    stub.install(
        Output(
            _jsonl(
                *_CODEX_STARTED,
                {
                    "type": "item.completed",
                    "item": {
                        "type": "command_execution",
                        "command": f"cat {shell}",
                        "exit_code": 0,
                        "status": "completed",
                    },
                },
                _CODEX_MESSAGE,
                _CODEX_COMPLETED,
            )
        )
    )

    result = stub.run(stub.job("read-only"))

    assert result.opened_paths == [str(before), str(after), str(child)]
    assert result.final_text == "done"


def _png(color: tuple[int, int, int], size: tuple[int, int]) -> bytes:
    picture = Image.new("RGB", size, color)
    picture.paste((255, 255, 255), (0, 0, size[0] // 2, size[1] // 2))
    buffer = BytesIO()
    picture.save(buffer, "PNG")
    return buffer.getvalue()


@CODEX_ONLY
def test_codex_records_resized_images_from_a_spawned_subagent(
    stub: Stub, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = stub.root / "codex"
    monkeypatch.setenv("CODEX_HOME", str(home))
    sessions = home / "sessions" / "2026" / "12" / "28"
    sessions.mkdir(parents=True)
    tree = stub.root / "tree"
    shown, hidden, small = tree / "shown.png", tree / "hidden.png", stub.root / "small.png"
    shown.write_bytes(_png((200, 0, 0), (200, 400)))
    hidden.write_bytes(_png((0, 0, 200), (200, 400)))
    small.write_bytes(_png((200, 0, 0), (100, 200)))
    (sessions / "rollout-2026-12-28T12-00-00-t.jsonl").write_text(
        _jsonl(
            _codex_item(
                {
                    "type": "CollabAgentToolCall",
                    "tool": "spawn_agent",
                    "sender_thread_id": "t",
                    "receiver_thread_ids": ["c"],
                }
            )
        ),
        encoding="utf-8",
    )
    (sessions / "rollout-2026-12-28T12-00-01-c.jsonl").write_text(
        _jsonl(_codex_view(hidden), _codex_view(shown), _codex_output(small)), encoding="utf-8"
    )
    stub.install(Output(_jsonl(*_CODEX_STARTED, _CODEX_MESSAGE, _CODEX_COMPLETED)))

    assert stub.run(stub.job("read-only")).opened_paths == [str(shown)]


@ANTIGRAVITY_ONLY
def test_antigravity_returns_the_answer_after_the_last_tool_call(stub: Stub) -> None:
    stub.install(
        Output(
            _jsonl(
                _antigravity_step("agent_response", text_delta="Looking.\n"),
                _antigravity_read("seen.png", "DONE"),
                _antigravity_step("agent_response", text_delta="done\n"),
                _antigravity_result(response="Looking.\ndone\n"),
            )
        )
    )

    assert stub.run(stub.job()).final_text == "done"


@ANTIGRAVITY_ONLY
def test_antigravity_review_records_only_successful_reads(stub: Stub) -> None:
    events = [
        _antigravity_read("seen.png", "ACTIVE"),
        _antigravity_read("seen.png", "DONE"),
        _antigravity_read("missing.png", "ERROR"),
        _antigravity_step("agent_response", text_delta="done"),
    ]
    stub.install(Output(_jsonl(*events, _antigravity_result())))

    assert stub.run(stub.job("read-only")).opened_paths == ["seen.png"]


@ANTIGRAVITY_ONLY
def test_antigravity_keeps_the_user_deny_rules(
    stub: Stub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = tmp_path / "home" / ".gemini" / "antigravity-cli" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"permissions": {"deny": ["command(rm)"]}}))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    stub.install(stub.spec.success)

    stub.run(stub.job())

    argv = stub.seen()["argv"]
    assert isinstance(argv, list)
    rules = json.loads(argv[argv.index("--settings") + 1])["permissions"]["deny"]
    assert rules == ["command(rm)", "command(canon)", "command(orchestra)"]


@ANTIGRAVITY_ONLY
@pytest.mark.parametrize(
    "settings_text",
    [
        "not json",
        "[]",
        '{"permissions": null}',
        '{"permissions": []}',
        '{"permissions": {"deny": "command(rm)"}}',
        '{"permissions": {"deny": null}}',
        '{"permissions": {"deny": ["command(rm)", 1]}}',
    ],
)
def test_antigravity_refuses_settings_whose_deny_rules_it_cannot_keep(
    stub: Stub, tmp_path: Path, settings_text: str
) -> None:
    settings = tmp_path / "home" / ".gemini" / "antigravity-cli" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(settings_text)
    stub.install(stub.spec.success)

    with pytest.raises(ValueError, match=re.escape(str(settings))):
        stub.run(stub.job())

    assert not (stub.root / "seen.json").exists()


@ANTIGRAVITY_ONLY
@pytest.mark.parametrize("settings_text", ["{}", '{"permissions": {}}'])
def test_antigravity_runs_when_the_user_has_no_deny_rules(
    stub: Stub, tmp_path: Path, settings_text: str
) -> None:
    settings = tmp_path / "home" / ".gemini" / "antigravity-cli" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(settings_text)
    stub.install(stub.spec.success)

    assert stub.run(stub.job()).status == "ok"


@OPENCODE_ONLY
@pytest.mark.parametrize(
    ("tools", "denied"),
    [("edit", []), ("read-only", [("edit", "*")])],
)
def test_opencode_denies_store_commands_and_read_only_edits(
    stub: Stub, tools: ToolMode, denied: list[tuple[str, str]]
) -> None:
    stub.install(stub.spec.success)

    stub.run(stub.job(tools))

    config = stub.seen()["opencode_config"]
    assert isinstance(config, str)
    rules = [("shell", "canon *"), ("shell", "orchestra *"), *denied]
    assert json.loads(config) == {
        "permissions": [
            {"action": action, "resource": resource, "effect": "deny"} for action, resource in rules
        ]
    }


@OPENCODE_ONLY
def test_opencode_review_answers_from_the_last_message_and_records_reads(stub: Stub) -> None:
    def read(path: str, status: str) -> dict[str, object]:
        return _opencode_event(
            "tool_use", tool="read", state={"status": status, "input": {"path": path}}
        )

    stub.install(
        Output(
            _jsonl(
                _opencode_event("text", "first", text="Looking."),
                read("seen.png", "completed"),
                read("missing.png", "error"),
                _opencode_event("step_finish", "first", reason="tool-calls"),
                _OPENCODE_TEXT,
                _OPENCODE_STOP,
            )
        )
    )

    result = stub.run(stub.job("read-only"))

    assert (result.final_text, result.opened_paths) == ("done", ["seen.png"])


@OPENCODE_ONLY
def test_opencode_output_that_stops_mid_turn_is_a_runner_fault(stub: Stub) -> None:
    stub.install(
        Output(_jsonl(_OPENCODE_TEXT, _opencode_event("step_finish", reason="tool-calls")))
    )

    result = stub.run(stub.job())

    assert (result.status, result.error_kind) == ("error", "output")


@CURSOR_ONLY
def test_a_cursor_build_keeps_a_blocked_line_written_before_a_tool_call(stub: Stub) -> None:
    def said(text: str) -> dict[str, object]:
        return {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}

    text = "BLOCKED item: environment: no tool\nI'll check once more."
    stub.install(
        Output(
            _stream(
                said("BLOCKED item: environment: no tool\n"),
                {"type": "tool_call", "subtype": "completed", "tool_call": {}},
                said("I'll check once more."),
                {**_CURSOR_RESULT, "result": text},
            )
        )
    )

    assert stub.run(stub.job()).final_text == text


@CLAUDE_ONLY
def test_a_claude_build_reports_the_paths_it_read(stub: Stub) -> None:
    read = {"type": "tool_use", "id": "r", "name": "Read", "input": {"file_path": "a.py"}}
    stub.install(
        Output(
            _stream(
                {"type": "assistant", "message": {"content": [read]}},
                {
                    "type": "user",
                    "message": {"content": [{"type": "tool_result", "tool_use_id": "r"}]},
                },
                _CLAUDE_RESULT,
            )
        )
    )

    assert stub.run(stub.job()).opened_paths == ["a.py"]


@pytest.mark.parametrize("stub", [SPECS[0], SPECS[2]], indirect=True, ids=["claude", "cursor"])
def test_a_crashed_build_is_not_named_by_what_its_stream_quotes(stub: Stub) -> None:
    stream = _stream({"type": "user", "message": {"content": "HTTP 401: rate limit"}})
    stub.install(Output(stream, code=1))

    result = stub.run(stub.job())

    assert (result.status, result.error_kind) == ("error", "crash")
    assert result.transcript is not None
    assert result.transcript.read_text() == stream
