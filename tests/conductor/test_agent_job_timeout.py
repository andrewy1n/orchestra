"""An agent job that reaches its time limit returns a timeout and leaves no process behind."""

from __future__ import annotations

import os
import signal
import sys
import time
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path

import pytest

from orchestra.conductor.agents import AgentJob, AgentResult, load_adapter
from orchestra.tools.sandbox import probe_sandbox

_CHILD = """\
import os, subprocess, sys, time
from pathlib import Path

role, pid_dir, writes_into, orphans = sys.argv[1:5]
Path(pid_dir, role).write_text(str(os.getpid()))
if role == "middle":
    subprocess.Popen(
        [sys.executable, __file__, "leaf", pid_dir, writes_into, orphans],
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if orphans == "yes":
        sys.exit(0)
    time.sleep(120)
elif writes_into == "-":
    time.sleep(120)
else:
    count = 0
    while True:
        count += 1
        Path(writes_into, f"stray-{count}.txt").write_text("x")
"""

_AGENT = """\
#!{python}
import os, subprocess, sys, time
from pathlib import Path

pid_dir = {pid_dir!r}
writes_into = os.environ["TMPDIR"] if {writes} else "-"
subprocess.Popen(
    [sys.executable, {child!r}, "middle", pid_dir, writes_into, {orphans!r}],
    start_new_session=True,
    stdin=subprocess.DEVNULL,
    stdout=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL,
)
deadline = time.monotonic() + 1.5
while time.monotonic() < deadline and len(list(Path(pid_dir).iterdir())) < 2:
    time.sleep(0.02)
sys.stdout.write("partial")
sys.stdout.flush()
time.sleep(120)
"""

_FAILING_PS = "#!/bin/sh\necho 'ps: cannot read the process table' >&2\nexit 1\n"


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    stat = Path(f"/proc/{pid}/stat")
    if stat.is_file():
        try:
            status = stat.read_text()
        except (FileNotFoundError, ProcessLookupError):
            return False
        return status.rsplit(")", 1)[1].split()[0] != "Z"
    return True


@pytest.mark.parametrize("error", [FileNotFoundError, ProcessLookupError])
def test_alive_treats_a_vanished_proc_stat_as_gone(
    monkeypatch: pytest.MonkeyPatch, error: type[OSError]
) -> None:
    pid = os.getpid()
    stat = Path(f"/proc/{pid}/stat")

    def is_file(path: Path) -> bool:
        assert path == stat
        return True

    def read_text(path: Path) -> str:
        assert path == stat
        raise error(path)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "is_file", is_file)
        patch.setattr(Path, "read_text", read_text)
        assert not _alive(pid)


def _read_pids(pid_dir: Path) -> dict[str, int]:
    return {path.name: int(path.read_text()) for path in pid_dir.iterdir()}


def _wait_gone(pids: list[int]) -> list[int]:
    deadline = time.monotonic() + 5
    survivors = [pid for pid in pids if _alive(pid)]
    while survivors and time.monotonic() < deadline:
        time.sleep(0.05)
        survivors = [pid for pid in survivors if _alive(pid)]
    return survivors


class Scene:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.pid_dir = root / "pids"

    def install(self, *, writes: bool, orphans: bool = False) -> None:
        child = self.root / "child.py"
        child.write_text(_CHILD)
        agent = self.root / "bin" / "claude"
        agent.write_text(
            _AGENT.format(
                python=sys.executable,
                pid_dir=str(self.pid_dir),
                child=str(child),
                writes=writes,
                orphans="yes" if orphans else "no",
            )
        )
        agent.chmod(0o755)

    def job(self, *, sandbox: bool) -> AgentJob:
        return AgentJob(
            role="build",
            prompt_file=self.root / "prompt.md",
            cwd=self.root / "tree",
            extra_dirs=(),
            allowed_paths=("**",),
            tools="edit",
            model=None,
            timeout_s=2,
            transcript_file=self.root / "job.transcript",
            sandbox=sandbox,
            sandbox_writable_paths=(self.pid_dir,),
        )

    def run(self, *, sandbox: bool) -> AgentResult:
        return load_adapter("claude-cli").run(self.job(sandbox=sandbox))


@pytest.fixture
def scene(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Scene]:
    (tmp_path / "bin").mkdir()
    (tmp_path / "tree").mkdir()
    (tmp_path / "pids").mkdir()
    (tmp_path / "prompt.md").write_text("do the task\n")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    made = Scene(tmp_path)
    yield made
    for pid in _read_pids(made.pid_dir).values():
        with suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)


def _require_sandbox() -> None:
    probe = probe_sandbox()
    if not probe.available:
        pytest.skip(probe.reason)


@pytest.mark.parametrize("sandbox", [False, True], ids=["plain", "sandboxed"])
def test_a_job_at_its_time_limit_stops_every_process_it_started(
    scene: Scene, sandbox: bool
) -> None:
    if sandbox:
        _require_sandbox()
    scene.install(writes=False)

    result = scene.run(sandbox=sandbox)

    pids = _read_pids(scene.pid_dir)
    assert sorted(pids) == ["leaf", "middle"]
    assert (result.status, result.error_kind) == ("timeout", "crash")
    assert "timed out after 2s" in result.final_text
    assert _wait_gone(list(pids.values())) == []


def test_a_job_at_its_time_limit_stops_a_process_whose_parent_exited(scene: Scene) -> None:
    scene.install(writes=False, orphans=True)

    result = scene.run(sandbox=False)

    pids = _read_pids(scene.pid_dir)
    assert sorted(pids) == ["leaf", "middle"]
    assert result.status == "timeout"
    assert _wait_gone([pids["leaf"]]) == []


def test_a_job_at_its_time_limit_keeps_the_output_it_had_written(scene: Scene) -> None:
    scene.install(writes=False)

    result = scene.run(sandbox=False)

    assert result.transcript is not None
    assert result.transcript.read_text() == "partial"


def test_a_process_that_still_writes_to_the_job_folder_does_not_crash_the_job(
    scene: Scene,
) -> None:
    _require_sandbox()
    scene.install(writes=True)
    ps = scene.root / "bin" / "ps"
    ps.write_text(_FAILING_PS)
    ps.chmod(0o755)

    result = scene.run(sandbox=True)

    assert sorted(_read_pids(scene.pid_dir)) == ["leaf", "middle"]
    assert (result.status, result.error_kind) == ("timeout", "crash")
    assert "timed out after 2s" in result.final_text


def test_an_unreadable_process_list_still_returns_the_timeout(scene: Scene) -> None:
    scene.install(writes=False)
    ps = scene.root / "bin" / "ps"
    ps.write_text(_FAILING_PS)
    ps.chmod(0o755)

    result = scene.run(sandbox=False)

    assert (result.status, result.error_kind) == ("timeout", "crash")
    assert result.transcript is not None
    assert result.transcript.read_text() == "partial"
