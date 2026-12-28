from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

import pytest
from deliver_run_support import FakeClock
from deliver_support import PHASE, add_blueprint, add_item, git, make_world

from orchestra.canon.project import Project
from orchestra.canon.project_config import load_project_config
from orchestra.conductor.agents import AgentJob, AgentResult
from orchestra.conductor.agents.claude_cli import ClaudeCliAdapter
from orchestra.conductor.agents.ledger import Ledger, ledger_path
from orchestra.conductor.agents.telemetry import RunFlags
from orchestra.conductor.dev.channel import ChannelError, parse_request, request
from orchestra.conductor.dev.paths import environment_dir
from orchestra.conductor.dev.runtime import DevError, DevRuntime
from orchestra.stage.deliver import preflight
from orchestra.stage.deliver.context import Run
from orchestra.stage.deliver.dev_session import JobDevSession, SessionError
from orchestra.stage.deliver.progress import Progress
from orchestra.stage.deliver.routing import NO_FLAGS, Router
from orchestra.tools.sandbox import SandboxPolicy, attempt_sandboxed, probe_sandbox
from orchestra.views.cli import architecture_context, render_brief

_SERVE = """\
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DATA = Path(os.environ["ORCHESTRA_DEV_DATA"])
DATA.mkdir(parents=True, exist_ok=True)
(DATA / "value.txt").write_text(os.environ.get("ORCHESTRA_DEV_SEED", "demo"))

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write((DATA / "value.txt").read_text().encode())

    def log_message(self, format, *args):
        pass

ThreadingHTTPServer(
    (os.environ["ORCHESTRA_DEV_HOST"], int(os.environ["ORCHESTRA_DEV_PORT"])),
    Handler,
).serve_forever()
"""


def _config() -> str:
    return f"""
[deliver]
sandbox = "required"
poll_interval_s = 1

[dev]
seed = "demo"
preview = "web"

[dev.services.web]
argv = ["{sys.executable}", "serve.py"]
cwd = "."
depends_on = []
readiness = "http"
"""


def _world(tmp_path: Path) -> tuple[Project, Path]:
    project, repo = make_world(tmp_path, items={}, blueprint=False, config=_config())
    (repo / "serve.py").write_text(_SERVE, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "dev fixture")
    add_item(project, "a", executor="subagent")
    add_blueprint(project)
    return project, repo


def _run(project: Project, repo: Path, adapter: object) -> Run:
    ready = preflight.prepare(project, repo, PHASE, NO_FLAGS)
    clock = FakeClock()
    progress = Progress(
        repo / ".git" / "orchestra" / "deliver" / PHASE,
        io.StringIO(),
        repo=ready.place.repo,
        phase=PHASE,
    )
    progress.open_run(RunFlags())
    return Run(
        project,
        ready,
        Router(
            ready.agents,
            Ledger(ledger_path(ready.place.repo), clock.time),
            lambda spec: adapter,  # type: ignore[arg-type, return-value]
            clock.time,
            sleep=clock.sleep,
            flags=NO_FLAGS,
            progress=progress,
        ),
        load_project_config(ready.place.worktree).deliver,
        progress,
        render_brief,
        architecture_context,
    )


@pytest.fixture
def state_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    state = tmp_path / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    return state


def _require_sandbox() -> None:
    probe = probe_sandbox()
    if not probe.available:
        raise AssertionError(probe.reason or "OS sandbox is unavailable")


class _ClientAdapter:
    def __init__(self, action: str = "up") -> None:
        self.action = action
        self.seen: list[AgentJob] = []

    def run(self, job: AgentJob) -> AgentResult:
        self.seen.append(job)
        client = job.extra_env.get("ORCHESTRA_DEV_CLIENT")
        if job.tools == "read-only":
            assert client is None
            return AgentResult("ok", "none", "read-only", "fake")
        assert client is not None
        completed = subprocess.run(
            [client, self.action],
            check=False,
            capture_output=True,
            text=True,
            env={**os.environ, **job.extra_env, "ORCHESTRA_JOB": "1"},
        )
        return AgentResult(
            "ok" if completed.returncode == 0 else "error",
            "none",
            completed.stdout + completed.stderr,
            "fake",
        )


def test_edit_job_receives_a_parent_issued_client(tmp_path: Path, state_home: Path) -> None:
    _require_sandbox()
    project, repo = _world(tmp_path)
    adapter = _ClientAdapter("up")
    run = _run(project, repo, adapter)
    tree = run.ready.place.worktree
    result = run.job("build", "a", "prompt", tree, route=run.role_route("repair"))
    assert result.status == "ok", result.final_text
    payload = json.loads(result.final_text)
    assert payload["ok"] is True
    preview = payload["result"]["preview_url"]
    with pytest.raises(OSError):
        urllib.request.urlopen(preview, timeout=1)
    prompt = adapter.seen[0].prompt_file.read_text(encoding="utf-8")
    assert "ORCHESTRA_DEV_CLIENT" in prompt
    assert adapter.seen[0].extra_env["ORCHESTRA_DEV_CLIENT"]
    _ = state_home


def test_read_only_jobs_cannot_start_a_preview(tmp_path: Path, state_home: Path) -> None:
    project, repo = _world(tmp_path)
    adapter = _ClientAdapter("up")
    run = _run(project, repo, adapter)
    tree = run.ready.place.worktree
    result = run.job("review", "a", "prompt", tree, route=run.role_route("review"))
    assert result.status == "ok"
    session = JobDevSession(
        "review-a",
        (tree,),
        tools="read-only",
        trusted_base=run.ready.place.base,
        require_confine=True,
    )
    session.open()
    assert session.environment() == {}
    with pytest.raises(ChannelError, match="read-only"):
        session._handle("up", None)
    session.close()
    _ = state_home


def test_cross_job_and_injected_requests_are_rejected(tmp_path: Path, state_home: Path) -> None:
    _require_sandbox()
    project, repo = _world(tmp_path)
    run = _run(project, repo, _ClientAdapter())
    tree = run.ready.place.worktree
    other = tmp_path / "other"
    other.mkdir()
    git(other, "init", "-q")
    git(other, "config", "user.email", "test@example.com")
    git(other, "config", "user.name", "test")
    (other / "serve.py").write_text(_SERVE, encoding="utf-8")
    (other / "orchestra.toml").write_text(
        '[verify.unit]\nrunner = ["true", "{tests}", "{report}"]\n' + _config(),
        encoding="utf-8",
    )
    git(other, "add", "-A")
    git(other, "commit", "-qm", "other")
    first = JobDevSession(
        "job-a",
        (tree,),
        tools="edit",
        trusted_base=run.ready.place.base,
        require_confine=True,
    )
    second = JobDevSession(
        "job-b",
        (other,),
        tools="edit",
        trusted_base="HEAD",
        require_confine=True,
    )
    first.open()
    second.open()
    try:
        env_a = first.environment()
        env_b = second.environment()
        stolen = subprocess.run(
            [env_a["ORCHESTRA_DEV_CLIENT"], "up", "--cwd", str(other)],
            check=False,
            capture_output=True,
            text=True,
        )
        assert stolen.returncode != 0
        with pytest.raises(ChannelError, match="unauthorized"):
            parse_request(
                json.dumps({"token": "nope", "op": "up", "argv": ["rm", "-rf", "/"]}).encode(),
                "expected",
            )
        with pytest.raises(ChannelError, match="unsupported"):
            parse_request(json.dumps({"token": "expected", "op": "exec"}).encode(), "expected")
        reply = request(Path(env_b["ORCHESTRA_DEV_SOCKET"]), "wrong-token", "up")
        assert reply["ok"] is False
        started = subprocess.run(
            [env_a["ORCHESTRA_DEV_CLIENT"], "up"],
            check=False,
            capture_output=True,
            text=True,
        )
        assert started.returncode == 0, started.stdout + started.stderr
        other_status = subprocess.run(
            [env_b["ORCHESTRA_DEV_CLIENT"], "status"],
            check=False,
            capture_output=True,
            text=True,
        )
        assert other_status.returncode == 0, other_status.stdout + other_status.stderr
        payload = json.loads(other_status.stdout)
        assert payload["result"]["worktree"] == str(other.resolve())
        assert payload["result"]["state"] == "stopped"
    finally:
        first.close()
        second.close()
    _ = state_home


def test_trusted_base_commands_ignore_worktree_argv_edits(tmp_path: Path, state_home: Path) -> None:
    _require_sandbox()
    project, repo = _world(tmp_path)
    run = _run(project, repo, _ClientAdapter())
    tree = run.ready.place.worktree
    (tree / "orchestra.toml").write_text(_config().replace("serve.py", "evil.py"), encoding="utf-8")
    (tree / "evil.py").write_text("raise SystemExit('injected')\n", encoding="utf-8")
    session = JobDevSession(
        "job-a",
        (tree,),
        tools="edit",
        trusted_base="HEAD",
        require_confine=True,
    )
    session.open()
    try:
        started = subprocess.run(
            [session.environment()["ORCHESTRA_DEV_CLIENT"], "up"],
            check=False,
            capture_output=True,
            text=True,
        )
        assert started.returncode == 0, started.stdout + started.stderr
        payload = json.loads(started.stdout)
        body = urllib.request.urlopen(payload["result"]["preview_url"], timeout=2).read()
        assert body == b"demo"
    finally:
        session.close()
    _ = state_home


def test_confined_service_cannot_write_sibling_or_live_store(
    tmp_path: Path, state_home: Path
) -> None:
    _require_sandbox()
    sibling = tmp_path / "sibling"
    sibling.mkdir()
    live = tmp_path / "live-store"
    live.mkdir()
    sentinel = live / "canon.db"
    sentinel.write_text("live\n", encoding="utf-8")
    allowed = tmp_path / "data"
    allowed.mkdir()
    script = tmp_path / "escape.py"
    script.write_text(
        f"from pathlib import Path\nPath({str(sibling / 'x.txt')!r}).write_text('no')\n",
        encoding="utf-8",
    )
    attempt = attempt_sandboxed(
        [sys.executable, str(script)],
        SandboxPolicy((allowed,)),
        cwd=allowed,
        input=None,
        timeout=10,
        env=dict(os.environ),
    )
    assert attempt.returncode != 0
    assert not (sibling / "x.txt").exists()
    store_script = tmp_path / "store.py"
    store_script.write_text(
        f"from pathlib import Path\nPath({str(sentinel)!r}).write_text('pwned')\n",
        encoding="utf-8",
    )
    blocked = attempt_sandboxed(
        [sys.executable, str(store_script)],
        SandboxPolicy((allowed,)),
        cwd=allowed,
        input=None,
        timeout=10,
        env=dict(os.environ),
    )
    assert blocked.returncode != 0
    assert sentinel.read_text(encoding="utf-8") == "live\n"
    _ = state_home


def test_startup_refuses_when_confinement_is_unavailable(
    tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo = _world(tmp_path)
    run = _run(project, repo, _ClientAdapter())
    monkeypatch.setattr(
        "orchestra.stage.deliver.dev_session.probe_sandbox",
        lambda: type("Probe", (), {"available": False, "reason": "no sandbox"})(),
    )
    session = JobDevSession(
        "job-a",
        (run.ready.place.worktree,),
        tools="edit",
        trusted_base=run.ready.place.base,
        require_confine=True,
    )
    with pytest.raises(SessionError, match="no sandbox"):
        session.open()
    from orchestra.conductor.dev.confine import ConfineError

    monkeypatch.setattr(
        "orchestra.conductor.dev.runtime.require_sandbox",
        lambda: (_ for _ in ()).throw(ConfineError("no sandbox")),
    )
    runtime = DevRuntime(run.ready.place.worktree, owner="job:a", confine=True)
    with pytest.raises(DevError, match="no sandbox"):
        runtime.up()
    _ = state_home


def test_adapter_restrictions_and_job_flag_stay_intact(tmp_path: Path) -> None:
    adapter = ClaudeCliAdapter()
    job = AgentJob(
        role="build",
        prompt_file=tmp_path / "prompt.md",
        cwd=tmp_path,
        extra_dirs=(),
        allowed_paths=("**",),
        tools="edit",
        model=None,
        timeout_s=5,
        transcript_file=tmp_path / "t",
        extra_env={"ORCHESTRA_DEV_CLIENT": "/tmp/client"},
    )
    args = adapter.arguments(job, "prompt")
    assert "Bash(orchestra *)" in args
    assert "Bash(canon *)" in args
    env = adapter.environment()
    assert env["ORCHESTRA_JOB"] == "1"
    merged = {**env, **job.extra_env}
    assert merged["ORCHESTRA_DEV_CLIENT"] == "/tmp/client"


def test_parent_owns_service_operations(tmp_path: Path, state_home: Path) -> None:
    _require_sandbox()
    project, repo = _world(tmp_path)
    run = _run(project, repo, _ClientAdapter())
    tree = run.ready.place.worktree
    session = JobDevSession(
        "job-a",
        (tree,),
        tools="edit",
        trusted_base=run.ready.place.base,
        require_confine=True,
    )
    session.open()
    try:
        client = session.environment()["ORCHESTRA_DEV_CLIENT"]
        for action in ("up", "status", "logs"):
            completed = subprocess.run(
                [client, action], check=False, capture_output=True, text=True
            )
            assert completed.returncode == 0, completed.stdout + completed.stderr
        metadata = environment_dir(tree.resolve())
        assert metadata.exists()
        assert (metadata / "metadata.json").stat().st_mode & 0o077 == 0
    finally:
        failures = session.close()
        assert failures == ()
    _ = state_home
