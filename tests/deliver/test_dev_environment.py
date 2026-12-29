from __future__ import annotations

import io
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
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
from orchestra.conductor.dev.channel import ChannelError, JobChannel, parse_request, request
from orchestra.conductor.dev.paths import environment_dir
from orchestra.conductor.dev.runtime import DevError, DevRuntime
from orchestra.conductor.dev.store import read_metadata
from orchestra.conductor.verification.review.demo_evidence import capture_demo_evidence
from orchestra.score.planning.blueprint import DemoSpec
from orchestra.stage.deliver import preflight
from orchestra.stage.deliver.context import Run
from orchestra.stage.deliver.dev_session import JobDevSession
from orchestra.stage.deliver.progress import Progress
from orchestra.stage.deliver.routing import NO_FLAGS, Router
from orchestra.tools.cli_tool import owned_processes
from orchestra.tools.git import Git
from orchestra.tools.sandbox import probe_sandbox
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
    monkeypatch.delenv("ORCHESTRA_PINNED_CODE", raising=False)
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


def _escape_script(targets: dict[str, Path]) -> str:
    return (
        "import json, os\n"
        "from pathlib import Path\n"
        f"targets = { ({name: str(path) for name, path in targets.items()})!r}\n"
        "outcome = {}\n"
        "for name, target in targets.items():\n"
        "    try:\n"
        "        Path(target).write_text('pwned')\n"
        "        outcome[name] = 'written'\n"
        "    except PermissionError:\n"
        "        outcome[name] = 'denied'\n"
        "data = Path(os.environ['ORCHESTRA_DEV_DATA'])\n"
        "(data / (Path(__file__).stem + '.json')).write_text(json.dumps(outcome))\n"
    )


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
    tree = tmp_path / "tree"
    tree.mkdir()
    git(tree, "init", "-q")
    git(tree, "config", "user.email", "test@example.com")
    git(tree, "config", "user.name", "test")
    env_dir = environment_dir(tree.resolve())
    targets = {
        "sibling": sibling / "x.txt",
        "store": sentinel,
        "worktree": tree / "escaped.txt",
        "metadata": env_dir / "metadata.json",
    }
    (tree / "serve.py").write_text(_escape_script(targets) + _SERVE, encoding="utf-8")
    (tree / "prepare.py").write_text(_escape_script(targets), encoding="utf-8")
    (tree / "orchestra.toml").write_text(
        '[verify.unit]\nrunner = ["true", "{tests}", "{report}"]\n'
        + _config()
        + f'prepare = ["{sys.executable}", "prepare.py"]\n',
        encoding="utf-8",
    )
    git(tree, "add", "-A")
    git(tree, "commit", "-qm", "confined fixture")
    session = JobDevSession(
        "job-a", (tree,), tools="edit", trusted_base="HEAD", require_confine=True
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
        assert urllib.request.urlopen(payload["result"]["preview_url"], timeout=2).read() == b"demo"
        for name in ("prepare", "serve"):
            outcome = json.loads((env_dir / "data" / f"{name}.json").read_text(encoding="utf-8"))
            assert outcome == dict.fromkeys(targets, "denied")
        assert not (sibling / "x.txt").exists()
        assert not (tree / "escaped.txt").exists()
        assert sentinel.read_text(encoding="utf-8") == "live\n"
    finally:
        assert session.close() == ()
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
        for action in ("up", "reset"):
            refused = subprocess.run([client, action], check=False, capture_output=True, text=True)
            assert refused.returncode == 1, refused.stdout + refused.stderr
            assert "no sandbox" in json.loads(refused.stdout)["error"]
        status = subprocess.run([client, "status"], check=False, capture_output=True, text=True)
        assert status.returncode == 0, status.stdout + status.stderr
        assert json.loads(status.stdout)["result"]["state"] == "stopped"
        assert not environment_dir(tree.resolve()).exists()
    finally:
        assert session.close() == ()
    from orchestra.conductor.dev.confine import ConfineError

    monkeypatch.setattr(
        "orchestra.conductor.dev.runtime.require_sandbox",
        lambda: (_ for _ in ()).throw(ConfineError("no sandbox")),
    )
    runtime = DevRuntime(tree, owner="job:a", confine=True)
    with pytest.raises(DevError, match="no sandbox"):
        runtime.up()
    _ = state_home


def test_edit_job_without_a_preview_runs_when_confinement_is_unavailable(
    tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo = _world(tmp_path)
    adapter = _ClientAdapter("status")
    run = _run(project, repo, adapter)
    monkeypatch.setattr(
        "orchestra.stage.deliver.dev_session.probe_sandbox",
        lambda: type("Probe", (), {"available": False, "reason": "no sandbox"})(),
    )
    tree = run.ready.place.worktree
    result = run.job("build", "a", "prompt", tree, route=run.role_route("repair"))
    assert result.status == "ok", result.final_text
    assert json.loads(result.final_text)["result"]["state"] == "stopped"
    _ = state_home


def test_successive_edit_jobs_share_the_worktree(tmp_path: Path, state_home: Path) -> None:
    _require_sandbox()
    project, repo = _world(tmp_path)
    adapter = _ClientAdapter("up")
    run = _run(project, repo, adapter)
    tree = run.ready.place.worktree
    for role in ("build", "fix"):
        result = run.job(role, "a", "prompt", tree, route=run.role_route("repair"))
        assert result.status == "ok", result.final_text
        assert json.loads(result.final_text)["result"]["owner"] == f"job:{role}-a"
        assert not (environment_dir(tree.resolve()) / "metadata.json").exists()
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


def test_close_reports_cleanup_errors_and_releases_the_other_trees(
    tmp_path: Path, state_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _require_sandbox()
    trees: list[Path] = []
    for name in ("one", "two"):
        tree = tmp_path / name
        tree.mkdir()
        git(tree, "init", "-q")
        git(tree, "config", "user.email", "test@example.com")
        git(tree, "config", "user.name", "test")
        (tree / "serve.py").write_text(_SERVE, encoding="utf-8")
        (tree / "orchestra.toml").write_text(
            '[verify.unit]\nrunner = ["true", "{tests}", "{report}"]\n' + _config(),
            encoding="utf-8",
        )
        git(tree, "add", "-A")
        git(tree, "commit", "-qm", "fixture")
        trees.append(tree.resolve())
    session = JobDevSession(
        "job-a", tuple(trees), tools="edit", trusted_base="HEAD", require_confine=True
    )
    session.open()
    client = Path(session.environment()["ORCHESTRA_DEV_CLIENT"])
    started = subprocess.run([str(client), "up"], check=False, capture_output=True, text=True)
    assert started.returncode == 0, started.stdout + started.stderr
    nested = client.parent / "nested" / "deeper"
    nested.mkdir(parents=True)
    (nested / "file").write_text("x", encoding="utf-8")
    nested.chmod(0o500)
    original = DevRuntime.release

    def release(self: DevRuntime) -> object:
        if self._cwd == trees[0]:
            raise ValueError("cannot read runtime metadata")
        return original(self)

    monkeypatch.setattr(DevRuntime, "release", release)
    failures = session.close()
    assert failures == (f"{trees[0]}: cannot read runtime metadata",)
    assert not (environment_dir(trees[1]) / "metadata.json").exists()
    assert not client.parent.exists()
    monkeypatch.setattr(DevRuntime, "release", original)
    assert session.close() == ()
    _ = state_home


def test_preview_channel_survives_a_disconnected_client(tmp_path: Path) -> None:
    entered = threading.Event()
    proceed = threading.Event()

    def handle(op: str, service: str | None) -> dict[str, object]:
        _ = service
        if op == "up":
            entered.set()
            proceed.wait(timeout=10)
        return {"ok": True, "op": op}

    socket_path = tmp_path / "dev.sock"
    channel = JobChannel(socket_path, "token", handle)  # type: ignore[arg-type]
    channel.start()
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.connect(str(socket_path))
            conn.sendall(json.dumps({"token": "token", "op": "up"}).encode() + b"\n")
            assert entered.wait(timeout=5)
        proceed.set()
        replies: list[object] = []
        worker = threading.Thread(
            target=lambda: replies.append(request(socket_path, "token", "status")), daemon=True
        )
        worker.start()
        worker.join(timeout=10)
        assert replies == [{"ok": True, "op": "status"}]
    finally:
        proceed.set()
        channel.close()


def test_demo_probe_uses_each_revision_under_an_older_driver_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _require_sandbox()
    source = Path(__file__).resolve().parents[2]
    tree = tmp_path / "revisions"
    ignore = shutil.ignore_patterns("__pycache__")
    shutil.copytree(source / "orchestra", tree / "orchestra", ignore=ignore)
    shutil.rmtree(tree / "orchestra" / "conductor" / "dev")
    driver = tmp_path / "driver"
    shutil.copytree(tree / "orchestra", driver / "orchestra")
    git(tree, "init", "-q")
    git(tree, "config", "user.email", "test@example.com")
    git(tree, "config", "user.name", "test")
    git(tree, "add", "-A")
    git(tree, "commit", "-qm", "base")
    base = Git(tree).head()
    shutil.copytree(
        source / "orchestra" / "conductor" / "dev", tree / "orchestra/conductor/dev", ignore=ignore
    )
    (tree / "scripts").mkdir()
    shutil.copy(source / "scripts" / "dev_runtime_probe.py", tree / "scripts")
    git(tree, "add", "-A")
    git(tree, "commit", "-qm", "head")
    monkeypatch.setenv("ORCHESTRA_PINNED_CODE", str(driver))
    spec = DemoSpec(
        "scripts/dev_runtime_probe.py",
        (("parallel-previews", "Parallel previews"), ("cancel-owner", "Cancel owner")),
    )
    manifest = capture_demo_evidence(tree, base=base, log_dir=tmp_path / "log", spec=spec)
    outputs = {scenario.id: scenario for scenario in manifest.scenarios}
    parallel = outputs["parallel-previews"]
    cancel = outputs["cancel-owner"]
    assert (
        parallel.after
        == "repeat-up True\nmutated mutated\nreset demo\nsibling demo demo\nlive live\n"
    )
    assert cancel.after == "cancelled stopped\nsibling demo\n"
    for scenario in (parallel, cancel):
        assert scenario.changed
        assert scenario.before == "ModuleNotFoundError: No module named 'orchestra.conductor.dev'"


def _preview_tree(root: Path) -> Path:
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "user.email", "test@example.com")
    git(root, "config", "user.name", "test")
    (root / "serve.py").write_text(_SERVE, encoding="utf-8")
    (root / "orchestra.toml").write_text(
        '[verify.unit]\nrunner = ["true", "{tests}", "{report}"]\n' + _config(), encoding="utf-8"
    )
    git(root, "add", "-A")
    git(root, "commit", "-qm", "fixture")
    return root.resolve()


@pytest.mark.parametrize("tamper", ["directory", "read-only", "no-access", "dangling-link"])
def test_close_releases_every_preview_when_the_socket_was_tampered_with(
    tmp_path: Path, state_home: Path, tamper: str
) -> None:
    _require_sandbox()
    trees = (_preview_tree(tmp_path / "one"), _preview_tree(tmp_path / "two"))
    session = JobDevSession("job-a", trees, tools="edit", trusted_base="HEAD", require_confine=True)
    session.open()
    env = session.environment()
    socket_path = Path(env["ORCHESTRA_DEV_SOCKET"])
    directory = socket_path.parent
    try:
        started = subprocess.run(
            [env["ORCHESTRA_DEV_CLIENT"], "up"], check=False, capture_output=True, text=True
        )
        assert started.returncode == 0, started.stdout + started.stderr
        urls = [result["preview_url"] for result in json.loads(started.stdout)["results"]]
        assert len(urls) == 2
        markers: list[str] = []
        for tree in trees:
            metadata = read_metadata(environment_dir(tree))
            assert metadata is not None
            markers.append(str(metadata["marker"]))
            assert (environment_dir(tree) / "data" / "value.txt").is_file()
        if tamper == "directory":
            socket_path.unlink()
            socket_path.mkdir()
            (socket_path / "inside").write_text("x", encoding="utf-8")
        elif tamper == "read-only":
            directory.chmod(0o500)
        elif tamper == "no-access":
            directory.chmod(0o000)
        else:
            socket_path.unlink()
            socket_path.symlink_to(tmp_path / "missing")
        failures = session.close()
        if tamper == "dangling-link":
            assert failures == ()
        else:
            assert len(failures) == 1
            assert "dev.sock" in failures[0]
        for tree, url, marker in zip(trees, urls, markers, strict=True):
            env_dir = environment_dir(tree)
            assert owned_processes(marker) == ()
            assert read_metadata(env_dir) is None
            assert list((env_dir / "data").iterdir()) == []
            assert list((env_dir / "tmp").iterdir()) == []
            with pytest.raises(OSError):
                urllib.request.urlopen(url, timeout=1)
        assert not directory.exists()
        assert session.environment() == {}
        assert session.close() == ()
    finally:
        if directory.exists():
            directory.chmod(0o700)
        session.close()
    _ = state_home
