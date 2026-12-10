"""The contract every `conductor.agent` adapter meets; a new adapter adds one `Spec`."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

from orchestra.conductor.agents import (
    AgentJob,
    AgentResult,
    ErrorKind,
    ToolMode,
    load_adapter,
)

PROMPT = "do the task\n"

_STUB = """#!{python}
import json, os, sys, time
seen = {{"argv": sys.argv[1:], "stdin": sys.stdin.read(), "cwd": os.getcwd(),
        "job": os.environ.get("ORCHESTRA_JOB"), "nested": os.environ.get("CLAUDECODE")}}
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
    argv = ["-p", "--output-format", "json", "--strict-mcp-config"]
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
    argv = ["-p", "--output-format", "json", "--trust"]
    if job.model:
        argv += ["--model", job.model]
    for directory in job.extra_dirs:
        argv += ["--add-dir", str(directory)]
    mode = ["--force"] if job.tools == "edit" else ["--mode", "ask"]
    return [*argv, *mode, "--", PROMPT]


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


@pytest.fixture(params=SPECS, ids=lambda spec: spec.adapter)
def stub(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Stub:
    (tmp_path / "bin").mkdir()
    (tmp_path / "tree").mkdir()
    (tmp_path / "prompt.md").write_text(PROMPT)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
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


def test_claude_reads_the_result_from_a_message_list(stub: Stub) -> None:
    if stub.spec.adapter != "claude-cli":
        pytest.skip("claude output shape")
    stub.install(Output(json.dumps([{"type": "system"}, _CLAUDE_RESULT])))

    assert stub.run(stub.job()).final_text == "done"


def test_claude_does_not_inherit_the_parent_session(stub: Stub) -> None:
    if stub.spec.adapter != "claude-cli":
        pytest.skip("claude environment")
    stub.install(stub.spec.success)

    stub.run(stub.job())

    assert stub.seen()["nested"] is None


def test_codex_recovers_from_an_error_that_the_turn_outlives(stub: Stub) -> None:
    if stub.spec.adapter != "codex":
        pytest.skip("codex output shape")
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


def test_codex_reports_an_error_event_that_no_turn_outlives(stub: Stub) -> None:
    if stub.spec.adapter != "codex":
        pytest.skip("codex output shape")
    stub.install(Output(_jsonl(*_CODEX_STARTED, {"type": "error", "message": "401"}), code=1))

    result = stub.run(stub.job())

    assert (result.status, result.error_kind, result.final_text) == ("error", "auth", "401")


@pytest.mark.parametrize(("size", "inline"), [(100_000, True), (100_001, False)])
def test_cursor_points_at_a_prompt_too_long_for_an_argument(
    stub: Stub, size: int, inline: bool
) -> None:
    if stub.spec.adapter != "cursor":
        pytest.skip("cursor prompt argument")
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
