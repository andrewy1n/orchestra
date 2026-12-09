from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

from orchestra.stage.deliver.runner import AgentJob, ClaudeCliRunner, JobFailed, JobRole

RESULT = {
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
_STUB = """#!{python}
import json, os, sys, time
seen = {{"argv": sys.argv[1:], "stdin": sys.stdin.read(), "cwd": os.getcwd(),
        "job": os.environ.get("ORCHESTRA_JOB"), "nested": os.environ.get("CLAUDECODE")}}
with open({record!r}, "w") as handle:
    json.dump(seen, handle)
time.sleep({sleep})
sys.stdout.write({output!r})
sys.exit({code})
"""


@dataclass
class Stub:
    bin: Path
    record: Path
    cwd: Path
    prompt: Path

    def install(self, output: str = json.dumps(RESULT), code: int = 0, sleep: float = 0) -> None:
        script = self.bin / "claude"
        script.write_text(
            _STUB.format(
                python=sys.executable,
                record=str(self.record),
                output=output,
                code=code,
                sleep=sleep,
            )
        )
        script.chmod(0o755)

    def job(self, role: JobRole = "build", timeout_s: int = 30) -> AgentJob:
        return AgentJob(role, self.prompt, self.cwd, timeout_s)

    def seen(self) -> dict[str, object]:
        return json.loads(self.record.read_text())


@pytest.fixture
def stub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Stub:
    found = Stub(tmp_path / "bin", tmp_path / "seen.json", tmp_path / "tree", tmp_path / "p.md")
    found.bin.mkdir()
    found.cwd.mkdir()
    found.prompt.write_text("do the task\n")
    monkeypatch.setenv("PATH", f"{found.bin}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("CLAUDECODE", "1")
    return found


def test_an_edit_job_sends_the_prompt_on_stdin_with_the_edit_tools(stub: Stub) -> None:
    stub.install()

    ClaudeCliRunner("some-model").run(stub.job())

    seen = stub.seen()
    assert seen["argv"] == [
        "-p",
        "--output-format",
        "json",
        "--strict-mcp-config",
        "--model",
        "some-model",
        "--allowedTools",
        "Read,Edit,Write,Glob,Grep,Bash",
        "--disallowedTools",
        "Bash(canon *)",
        "Bash(orchestra *)",
    ]
    assert seen["stdin"] == "do the task\n"
    assert seen["cwd"] == str(stub.cwd)
    assert seen["job"] == "1"
    assert seen["nested"] is None


@pytest.mark.parametrize("role", ["review", "outcome"])
def test_a_read_only_job_gets_no_edit_or_write_tool(stub: Stub, role: JobRole) -> None:
    stub.install()

    ClaudeCliRunner().run(stub.job(role))

    argv = stub.seen()["argv"]
    assert isinstance(argv, list)
    assert "--model" not in argv
    assert argv[argv.index("--allowedTools") + 1] == "Read,Glob,Grep,Bash"
    assert argv[argv.index("--disallowedTools") + 1 :] == [
        "Bash(canon *)",
        "Bash(orchestra *)",
        "Edit",
        "Write",
        "NotebookEdit",
    ]


def test_a_job_can_reach_the_other_directories_it_names(stub: Stub, tmp_path: Path) -> None:
    stub.install()

    ClaudeCliRunner().run(
        AgentJob("batch", stub.prompt, stub.cwd, 30, (tmp_path / "one", tmp_path / "two"))
    )

    argv = stub.seen()["argv"]
    assert isinstance(argv, list)
    start = argv.index("--add-dir")
    assert argv[start + 1 : start + 3] == [str(tmp_path / "one"), str(tmp_path / "two")]


def test_the_result_carries_the_text_tokens_and_cost(stub: Stub) -> None:
    stub.install()

    result = ClaudeCliRunner().run(stub.job())

    assert (result.final_text, result.is_error) == ("done", False)
    assert (result.tokens_total, result.cost_usd) == (10, 0.25)


def test_the_result_is_read_from_a_message_list(stub: Stub) -> None:
    stub.install(json.dumps([{"type": "system"}, RESULT]))

    assert ClaudeCliRunner().run(stub.job()).final_text == "done"


def test_an_error_result_with_a_failing_exit_keeps_its_cost(stub: Stub) -> None:
    stub.install(json.dumps({**RESULT, "is_error": True, "result": "rate limit"}), code=1)

    result = ClaudeCliRunner().run(stub.job())

    assert (result.is_error, result.final_text, result.tokens_total) == (True, "rate limit", 10)


@pytest.mark.parametrize("output", ["not json", '{"type": "system"}'])
def test_output_without_a_result_is_a_failed_job(stub: Stub, output: str) -> None:
    stub.install(output, code=2)

    with pytest.raises(JobFailed, match="code 2 and no result"):
        ClaudeCliRunner().run(stub.job())


def test_a_job_that_outruns_its_timeout_is_a_failed_job(stub: Stub) -> None:
    stub.install(sleep=30)

    with pytest.raises(JobFailed, match="timed out after 1s"):
        ClaudeCliRunner().run(stub.job(timeout_s=1))
