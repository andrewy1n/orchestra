from __future__ import annotations

import subprocess
import sys
import threading
import time
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import ClassVar, Literal, overload

import pytest

from orchestra.tools.cli_tool import CliTool, process_alive, run_subprocess
from orchestra.tools.errors import ToolError, ToolTimeoutError


class FakeRun:
    def __init__(
        self,
        stdout: str = "",
        stderr: str = "",
        returncode: int = 0,
        raises: BaseException | None = None,
    ) -> None:
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode
        self.raises = raises
        self.argv: list[str] = []
        self.kwargs: dict[str, object] = {}
        self.calls: list[dict[str, object]] = []

    @overload
    def __call__(
        self,
        argv: Sequence[str],
        *,
        cwd: Path,
        input: str | None,
        timeout: float | None,
        capture_output: bool,
        text: Literal[True],
        check: bool,
        env: Mapping[str, str] | None,
    ) -> subprocess.CompletedProcess[str]: ...

    @overload
    def __call__(
        self,
        argv: Sequence[str],
        *,
        cwd: Path,
        input: bytes | None,
        timeout: float | None,
        capture_output: bool,
        text: Literal[False],
        check: bool,
        env: Mapping[str, str] | None,
    ) -> subprocess.CompletedProcess[bytes]: ...

    def __call__(
        self,
        argv: Sequence[str],
        *,
        cwd: Path,
        input: str | bytes | None,
        timeout: float | None,
        capture_output: bool,
        text: bool,
        check: bool,
        env: Mapping[str, str] | None,
    ) -> subprocess.CompletedProcess[str] | subprocess.CompletedProcess[bytes]:
        if list(argv)[1:] == ["--version"]:
            return subprocess.CompletedProcess(list(argv), 0, f"{argv[0]} version 1.0.0\n", "")
        self.argv = list(argv)
        self.kwargs = {
            "cwd": cwd,
            "input": input,
            "timeout": timeout,
            "capture_output": capture_output,
            "text": text,
            "check": check,
            "env": env,
        }
        self.calls.append(self.kwargs)
        if self.raises is not None:
            raise self.raises
        if not text:
            return subprocess.CompletedProcess(
                list(argv), self.returncode, self.stdout.encode(), self.stderr.encode()
            )
        return subprocess.CompletedProcess(list(argv), self.returncode, self.stdout, self.stderr)


class FakeTool(CliTool):
    executable: ClassVar[str] = "faketool"

    def text(self, *args: str, input: str | None = None) -> str:
        return self._text(*args, input=input)

    def raw(self, *args: str, input: bytes | None = None) -> bytes:
        return self._execute_bytes(args, input).stdout

    def json(self, *args: str) -> object:
        return self._json(*args)


class PythonTool(CliTool):
    executable: ClassVar[str] = sys.executable

    def text(self, *args: str) -> str:
        return self._text(*args)


def make(run: FakeRun, timeout: float = 30.0) -> FakeTool:
    return FakeTool(Path("/work"), run=run, timeout=timeout)


def test_runs_executable_then_args() -> None:
    run = FakeRun()
    make(run).text("a", "b")
    assert run.argv == ["faketool", "a", "b"]


def test_passes_cwd() -> None:
    run = FakeRun()
    make(run).text("a")
    assert run.kwargs["cwd"] == Path("/work")


def test_passes_timeout() -> None:
    run = FakeRun()
    make(run, timeout=7.5).text("a")
    assert run.kwargs["timeout"] == 7.5


def test_requests_captured_text_without_check() -> None:
    run = FakeRun()
    make(run).text("a", input="in")
    assert run.kwargs["capture_output"] is True
    assert run.kwargs["text"] is True
    assert run.kwargs["check"] is False
    assert run.kwargs["input"] == "in"


def test_text_returns_stripped_stdout() -> None:
    assert make(FakeRun(stdout="  out\n")).text("a") == "out"


def test_nonzero_exit_raises_tool_error() -> None:
    with pytest.raises(ToolError):
        make(FakeRun(returncode=2)).text("a")


def test_tool_error_holds_argv() -> None:
    with pytest.raises(ToolError) as info:
        make(FakeRun(returncode=2)).text("a", "b")
    assert info.value.argv == ("faketool", "a", "b")


def test_tool_error_holds_returncode() -> None:
    with pytest.raises(ToolError) as info:
        make(FakeRun(returncode=3)).text("a")
    assert info.value.returncode == 3


def test_tool_error_holds_stderr() -> None:
    with pytest.raises(ToolError) as info:
        make(FakeRun(returncode=1, stderr="bad thing")).text("a")
    assert info.value.stderr == "bad thing"


def test_os_error_raises_tool_error() -> None:
    with pytest.raises(ToolError) as info:
        make(FakeRun(raises=FileNotFoundError("nope"))).text("a")
    assert info.value.returncode is None


def test_timeout_raises_tool_timeout_error() -> None:
    expired = subprocess.TimeoutExpired(["faketool"], 1.0)
    with pytest.raises(ToolTimeoutError) as info:
        make(FakeRun(raises=expired)).text("a")
    assert info.value.returncode is None


def test_json_returns_parsed_value() -> None:
    assert make(FakeRun(stdout='{"a": [1, null]}')).json("a") == {"a": [1, None]}


def test_invalid_json_raises_tool_error() -> None:
    with pytest.raises(ToolError):
        make(FakeRun(stdout="not json")).json("a")


def test_default_run_fn_runs_real_process(tmp_path: Path) -> None:
    tool = PythonTool(tmp_path)
    assert tool.text("-c", "print('ok')") == "ok"


def test_env_passed_to_every_call() -> None:
    run = FakeRun()
    env = {"GIT_DIR": "x"}
    tool = FakeTool(Path("/work"), run=run, env=env)
    tool.text("a")
    tool.raw("b")
    assert [call["env"] for call in run.calls] == [env, env]


def test_env_defaults_to_none() -> None:
    run = FakeRun()
    make(run).text("a")
    assert run.kwargs["env"] is None


def test_run_fn_bytes_mode() -> None:
    run = FakeRun(stdout="out")
    result = FakeTool(Path("/work"), run=run).raw("a", input=b"in")
    assert result == b"out"
    assert run.kwargs["text"] is False
    assert run.kwargs["input"] == b"in"


def test_bytes_mode_nonzero_exit_raises_tool_error() -> None:
    with pytest.raises(ToolError) as info:
        FakeTool(Path("/work"), run=FakeRun(returncode=2, stderr="bad")).raw("a")
    assert info.value.returncode == 2
    assert info.value.stderr == "bad"


def test_bytes_mode_os_error_raises_tool_error() -> None:
    with pytest.raises(ToolError):
        FakeTool(Path("/work"), run=FakeRun(raises=FileNotFoundError("nope"))).raw("a")


def test_run_subprocess_forwards_env(tmp_path: Path) -> None:
    result = run_subprocess(
        [sys.executable, "-c", "import os; print(os.environ['ORCH_TEST_ENV'])"],
        cwd=tmp_path,
        input=None,
        timeout=30.0,
        capture_output=True,
        text=True,
        check=False,
        env={"ORCH_TEST_ENV": "forwarded"},
    )
    assert result.stdout.strip() == "forwarded"


def test_run_subprocess_bytes_round_trip(tmp_path: Path) -> None:
    result = run_subprocess(
        [sys.executable, "-c", "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"],
        cwd=tmp_path,
        input=b"\xff\x00",
        timeout=30.0,
        capture_output=True,
        text=False,
        check=False,
        env=None,
    )
    assert result.stdout == b"\xff\x00"


def test_run_fn_accepts_no_timeout(tmp_path: Path) -> None:
    result = run_subprocess(
        [sys.executable, "-c", "print('ok')"],
        cwd=tmp_path,
        input=None,
        timeout=None,
        capture_output=True,
        text=True,
        check=False,
        env=None,
    )
    assert result.stdout.strip() == "ok"


def test_replace_process_keeps_the_current_pid(tmp_path: Path) -> None:
    if sys.platform == "win32":
        pytest.skip("process replacement requires a Unix host")
    replaced = CliTool(tmp_path, timeout=10).capture_group(
        [
            sys.executable,
            "-c",
            "import os, sys\n"
            "from pathlib import Path\n"
            "from orchestra.tools.cli_tool import CliTool\n"
            "print(os.getpid(), flush=True)\n"
            "CliTool(Path('.')).replace_process("
            "[sys.executable, '-c', 'import os; print(os.getpid())'])\n",
        ]
    )
    assert replaced.returncode == 0, replaced.stderr
    pids = [line.strip() for line in replaced.stdout.splitlines() if line.strip()]
    assert len(pids) == 2
    assert pids[0] == pids[1]


def test_started_process_exposes_exit_status(tmp_path: Path) -> None:
    tool = PythonTool(tmp_path)
    process = tool.start_process([sys.executable, "-c", "raise SystemExit(7)"])

    assert process.wait(timeout=5) == 7
    assert process.returncode == 7


def test_started_process_can_stop_its_process_group(tmp_path: Path) -> None:
    if sys.platform == "win32":
        pytest.skip("process groups require a Unix host")
    tool = PythonTool(tmp_path)
    process = tool.start_process([sys.executable, "-c", "import time; time.sleep(30)"])
    time.sleep(0.05)

    process.terminate_group()

    assert process.wait(timeout=5) < 0


def test_bytes_mode_timeout_raises_tool_timeout_error() -> None:
    expired = subprocess.TimeoutExpired(["faketool"], 1.0)
    with pytest.raises(ToolTimeoutError):
        FakeTool(Path("/work"), run=FakeRun(raises=expired)).raw("a")


def test_process_wait_timeout_raises_tool_timeout_error(tmp_path: Path) -> None:
    tool = PythonTool(tmp_path)
    process = tool.start_process([sys.executable, "-c", "import time; time.sleep(0.25)"])
    try:
        with pytest.raises(ToolTimeoutError):
            process.wait(timeout=0)
    finally:
        process.wait(timeout=5)


def test_tree_output_reaches_the_file_while_the_command_runs(tmp_path: Path) -> None:
    output, release = tmp_path / "out", tmp_path / "release"
    script = (
        "import sys, time, pathlib\n"
        "print('first', flush=True)\n"
        f"while not pathlib.Path({str(release)!r}).exists(): time.sleep(0.02)\n"
        "print('last')\n"
        "print('noise', file=sys.stderr)\n"
    )
    seen: list[str] = []

    def watch() -> None:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not (output.is_file() and output.read_text()):
            time.sleep(0.02)
        seen.append(output.read_text())
        release.touch()

    watcher = threading.Thread(target=watch)
    watcher.start()
    attempt = PythonTool(tmp_path, timeout=20).attempt_tree(["-c", script], None, output=output)
    watcher.join()

    assert seen == ["first\n"]
    assert (attempt.stdout, attempt.stderr) == ("first\nlast\n", "noise\n")


def test_tree_output_is_kept_when_the_command_times_out(tmp_path: Path) -> None:
    output = tmp_path / "out"
    script = "import time\nprint('kept', flush=True)\ntime.sleep(30)\n"

    attempt = PythonTool(tmp_path, timeout=1).attempt_tree(["-c", script], None, output=output)

    assert attempt.timed_out
    assert attempt.stdout == output.read_text() == "kept\n"


def test_tree_output_is_kept_when_the_run_is_interrupted(tmp_path: Path) -> None:
    output = tmp_path / "out"
    script = "import time\nprint('kept', flush=True)\ntime.sleep(30)\n"

    def interrupt() -> bool:
        if output.read_text():
            raise KeyboardInterrupt
        return False

    with pytest.raises(KeyboardInterrupt):
        PythonTool(tmp_path, timeout=20).attempt_tree(
            ["-c", script], None, output=output, paused=interrupt
        )

    assert output.read_text() == "kept\n"


def test_a_command_that_cannot_start_leaves_no_output_file(tmp_path: Path) -> None:
    output = tmp_path / "out"

    attempt = FakeTool(tmp_path / "missing").attempt_tree([], None, output=output)

    assert attempt.returncode is None
    assert not output.exists()


def test_a_pausable_command_receives_input_larger_than_a_pipe(tmp_path: Path) -> None:
    script = "import sys, time\ntime.sleep(0.5)\nprint(len(sys.stdin.read()))\n"

    attempt = PythonTool(tmp_path, timeout=20).attempt_tree(
        ["-c", script], "x" * 1_000_000, paused=lambda: False
    )

    assert attempt.stdout == "1000000\n"


@pytest.mark.parametrize(("paused", "timed_out"), [(True, False), (False, True)])
def test_a_paused_command_gets_its_limit_moved(
    tmp_path: Path, paused: bool, timed_out: bool
) -> None:
    attempt = PythonTool(tmp_path, timeout=1).attempt_tree(
        ["-c", "import time; time.sleep(1.5)"], None, paused=lambda: paused
    )

    assert attempt.timed_out is timed_out


def test_mirrored_output_is_readable_while_the_command_runs(tmp_path: Path) -> None:
    mirror = tmp_path / "check.log"
    gate = tmp_path / "gate"
    script = (
        "import pathlib, sys, time\n"
        "print('first', flush=True)\n"
        f"gate = pathlib.Path({str(gate)!r})\n"
        "while not gate.exists():\n    time.sleep(0.01)\n"
        "print('last', file=sys.stderr)\n"
        "raise SystemExit(3)\n"
    )
    with ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(
            CliTool(tmp_path, timeout=30).capture_group,
            [sys.executable, "-c", script],
            mirror=mirror,
        )
        deadline = time.monotonic() + 20
        while not mirror.is_file() or "first" not in mirror.read_text(encoding="utf-8"):
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert not running.done()
        gate.touch()
        result = running.result(timeout=20)

    assert (result.returncode, result.stdout, result.stderr) == (3, "first\n", "last\n")
    assert mirror.read_text(encoding="utf-8") == "first\nlast\n"


def test_mirrored_command_stops_its_process_group_on_timeout(tmp_path: Path) -> None:
    child = tmp_path / "child"
    command = ["sh", "-c", f"sleep 60 & echo $! > {child}; echo started; wait"]

    with pytest.raises(subprocess.TimeoutExpired):
        CliTool(tmp_path, timeout=1).capture_group(command, mirror=tmp_path / "check.log")

    assert (tmp_path / "check.log").read_text(encoding="utf-8") == "started\n"
    assert not process_alive(int(child.read_text(encoding="utf-8")))
