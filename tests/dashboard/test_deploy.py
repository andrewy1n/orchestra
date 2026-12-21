import json
import os
import shutil
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from dashboard.deployment import __main__ as deploy
from dashboard.deployment.__main__ import DeployError, Deployment, Releases
from orchestra.canon.project import CANON_STORE_ENV
from orchestra.canon.workspace import ORCHESTRA_STORE_ENV
from orchestra.tools import Git


def commit(git: Git, subject: str) -> str:
    git.text(
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.com",
        "commit",
        "--allow-empty",
        "-m",
        subject,
    )
    return git.head()


@pytest.fixture
def local_deployment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Deployment, Git]:
    origin = tmp_path / "origin"
    origin.mkdir()
    git = Git(origin)
    git.text("init", "-b", "main")
    commit(git, "Initial dashboard")
    source = tmp_path / "source"
    git.text("clone", str(origin), str(source))
    units = tmp_path / "units"
    units.mkdir()
    state = tmp_path / "state"
    state.mkdir()
    deployment = Deployment(source, source, state, units, 0)
    (units / deployment.service).touch()

    def build(target: Deployment, git_client: Git, sha: str) -> str:
        assert git_client.root() == target.source
        candidate = f"{sha}-candidate"
        (target.state / "versions" / candidate).mkdir(parents=True)
        return candidate

    def probe_candidate(target: Deployment, release: str) -> None:
        assert (target.state / "versions" / release).is_dir()

    def readiness_error(target: Deployment, release: str, endpoint: str) -> str | None:
        return None if target.live.resolve().name == release else "wrong release"

    def control(target: Deployment, *args: str) -> str:
        assert args[-1] == target.service
        return ""

    monkeypatch.setattr(Deployment, "build", build)
    monkeypatch.setattr(Deployment, "probe_candidate", probe_candidate)
    monkeypatch.setattr(Deployment, "readiness_error", readiness_error)
    monkeypatch.setattr(Deployment, "control", control)
    return deployment, git


def _quoted_unit(value: str, *, command: bool = False) -> str:
    literal = value.replace("%", "%%")
    return json.dumps(literal.replace("$", "$$") if command else literal, ensure_ascii=False)


def _pre_phase_service_unit(deployment: Deployment, project: Path, store_path: Path) -> bytes:
    python = _quoted_unit(str(deployment.live / "bin" / "python"), command=True)
    store = _quoted_unit(f"{CANON_STORE_ENV}={store_path}")
    path = _quoted_unit(f"PATH={os.environ.get('PATH', os.defpath)}")
    working_directory = str(project).replace("%", "%%")
    return f"""[Unit]
Description=Orchestra dashboard on port {deployment.port}

[Service]
WorkingDirectory={working_directory}
Environment={store}
Environment={path}
UnsetEnvironment={ORCHESTRA_STORE_ENV}
ExecStart={python} -I -m dashboard.backend.server --port {deployment.port}
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
""".encode()


def test_update_fetches_main_without_changing_source_and_rolls_back(
    local_deployment: tuple[Deployment, Git],
) -> None:
    deployment, origin = local_deployment
    first = origin.head()
    deployment.update()
    initial = deployment.releases()
    assert initial == Releases(f"{first}-candidate")
    deployment.update()
    assert deployment.releases() == initial

    second = commit(origin, "Next dashboard")
    deployment.update()
    assert deployment.releases() == Releases(f"{second}-candidate", initial.current)
    assert Git(deployment.source).head() == first
    assert deployment.live.resolve().name == f"{second}-candidate"

    deployment.rollback()
    assert deployment.live.resolve().name == initial.current
    assert deployment.releases() == Releases(initial.current, f"{second}-candidate")
    assert (deployment.state / "paused").exists()


def test_build_and_activation_failures_keep_the_previous_release(
    local_deployment: tuple[Deployment, Git], monkeypatch: pytest.MonkeyPatch
) -> None:
    deployment, origin = local_deployment
    deployment.update()
    initial = deployment.releases()
    commit(origin, "Broken dashboard")

    def failed_build(target: Deployment, git_client: Git, sha: str) -> str:
        raise DeployError("build failed")

    with monkeypatch.context() as patch:
        patch.setattr(Deployment, "build", failed_build)
        with pytest.raises(DeployError, match="build failed"):
            deployment.update()
    assert deployment.releases() == initial
    assert deployment.live.resolve().name == initial.current

    def failed_activation(target: Deployment, *args: str) -> str:
        if target.live.resolve().name != initial.current:
            raise DeployError("service failed to start")
        return ""

    monkeypatch.setattr(Deployment, "control", failed_activation)
    with pytest.raises(DeployError, match="Restored"):
        deployment.update()
    assert deployment.releases() == initial
    assert deployment.live.resolve().name == initial.current


def test_install_binds_the_primary_store_and_enables_the_timer(
    tmp_path: Path, store: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = tmp_path / "project with spaces"
    store.rename(project)
    source = project
    launcher = source / "dashboard" / "bin" / "deploy"
    launcher.parent.mkdir(parents=True)
    launcher.touch()
    state = tmp_path / "state" / "orchestra" / "dashboard" / "8765"
    state.mkdir(parents=True)
    units = tmp_path / "config" / "systemd" / "user"
    deployment = Deployment(source, project, state, units, 8765)
    calls: list[tuple[str, ...]] = []

    def control(target: Deployment, *args: str) -> str:
        calls.append(args)
        return ""

    def update(target: Deployment) -> None:
        assert (target.units / target.service).is_file()
        calls.append(("update",))

    monkeypatch.delenv("CANON_STORE", raising=False)
    monkeypatch.delenv("ORCHESTRA_STORE", raising=False)
    monkeypatch.setattr(Deployment, "control", control)
    monkeypatch.setattr(Deployment, "update", update)
    deployment.install(auto_update=True)

    service = (units / deployment.service).read_text()
    assert f"WorkingDirectory={project}\n" in service
    assert f'Environment="CANON_STORE={project / ".canon"}"\n' in service
    assert "-I -m dashboard.backend.server --port 8765" in service
    updater = (units / deployment.timer.replace(".timer", ".service")).read_text()
    assert (
        f'ExecStart="{source / "dashboard/bin/deploy"}" --port 8765 update --automatic' in updater
    )
    assert "OnUnitInactiveSec=5min" in (units / deployment.timer).read_text()
    assert deployment.updater_problem() is None
    launcher.unlink()
    deployment.status()
    assert f"Automatic updater script is missing: {launcher}" in capsys.readouterr().out
    assert calls == [
        ("daemon-reload",),
        ("update",),
        ("enable", deployment.service),
        ("enable", "--now", deployment.timer),
    ]


def test_install_rejects_a_worktree_or_a_missing_launcher(tmp_path: Path) -> None:
    deployment = Deployment(tmp_path / "worktree", tmp_path, tmp_path / "state", tmp_path, 8765)
    with pytest.raises(DeployError, match="primary checkout"):
        deployment.install(auto_update=True)
    with pytest.raises(DeployError, match="deploy launcher is missing"):
        replace(deployment, source=tmp_path).install(auto_update=True)


def test_git_fetch_install_preserves_default_service(
    tmp_path: Path, store: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    launcher = store / "dashboard" / "bin" / "deploy"
    launcher.parent.mkdir(parents=True)
    launcher.touch()
    state = tmp_path / "state/orchestra/dashboard/8765"
    state.mkdir(parents=True)
    units = tmp_path / "config/systemd/user"
    deployment = Deployment(store, store, state, units, 8765)
    calls: list[tuple[str, ...]] = []

    def control(_target: Deployment, *args: str) -> str:
        calls.append(args)
        return ""

    def update(_target: Deployment) -> None:
        pass

    monkeypatch.delenv("CANON_STORE", raising=False)
    monkeypatch.delenv("ORCHESTRA_STORE", raising=False)
    monkeypatch.setattr(Deployment, "control", control)
    monkeypatch.setattr(Deployment, "update", update)
    deployment.install(auto_update=False)
    service = deployment.units / deployment.service
    default_service = service.read_bytes()
    assert default_service == _pre_phase_service_unit(deployment, store, store / ".canon")
    assert list(deployment.units.iterdir()) == [service]
    assert calls == [("daemon-reload",), ("enable", deployment.service)]
    deployment.status()
    assert "Git fetch:" not in capsys.readouterr().out

    with pytest.raises(DeployError, match="git switch --detach"):
        deployment.install(auto_update=False, git_fetch=True)
    assert list(deployment.units.iterdir()) == [service]

    git = Git(store)
    git.text("remote", "add", "origin", str(store))
    git.text("branch", "-M", "main")
    git.text("switch", "--detach")
    git_path = shutil.which("git")
    assert git_path is not None
    with monkeypatch.context() as missing_git:
        missing_git.setenv("PATH", str(tmp_path / "no-executables"))
        with pytest.raises(DeployError, match="git switch --detach"):
            deployment.install(auto_update=False, git_fetch=True)
    assert list(deployment.units.iterdir()) == [service]

    calls.clear()
    monkeypatch.setattr(deploy, "__file__", str(store / "dashboard/deployment/__main__.py"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(sys, "argv", ["deploy", "install", "--git-fetch"])
    assert deploy.main() == 0
    assert service.read_bytes() == default_service
    assert service.read_bytes() == _pre_phase_service_unit(deployment, store, store / ".canon")
    fetch_service = (units / "orchestra-dashboard-fetch-8765.service").read_text()
    assert f"WorkingDirectory={store}\n" in fetch_service
    assert "Type=oneshot\n" in fetch_service
    assert "Environment=GIT_TERMINAL_PROMPT=0\n" in fetch_service
    assert (
        f'ExecStart="{Path(git_path).absolute()}" fetch --no-tags --prune origin '
        "+refs/heads/main:refs/heads/main +refs/heads/phase/*:refs/heads/phase/*\n"
    ) in fetch_service
    timer = (units / "orchestra-dashboard-fetch-8765.timer").read_text()
    assert "OnStartupSec=1min\nOnUnitInactiveSec=1min\n" in timer
    assert calls == [
        ("daemon-reload",),
        ("enable", deployment.service),
        ("enable", "--now", "orchestra-dashboard-fetch-8765.timer"),
    ]
    monkeypatch.setattr(sys, "argv", ["deploy", "status"])
    assert deploy.main() == 0
    assert "Git fetch: orchestra-dashboard-fetch-8765.timer installed" in capsys.readouterr().out


@pytest.fixture
def fetch_checkout(tmp_path: Path) -> tuple[Deployment, Git, Git]:
    origin = Git(tmp_path / "origin")
    (tmp_path / "origin").mkdir()
    origin.text("init", "-b", "main")
    commit(origin, "Initial")
    origin.text("branch", "phase/shared")
    source = tmp_path / "source"
    origin.text("clone", str(tmp_path / "origin"), str(source))
    git = Git(source)
    git.text("switch", "--detach")
    git.text("branch", "phase/shared", "origin/phase/shared")
    deployment = Deployment(source, source, tmp_path / "state", tmp_path / "units", 8765)
    return deployment, git, origin


def test_fetch_check_accepts_branches_that_match_or_trail_origin(
    fetch_checkout: tuple[Deployment, Git, Git],
) -> None:
    deployment, git, origin = fetch_checkout
    origin.text("switch", "phase/shared")
    commit(origin, "Pushed from the laptop")
    deployment.check_fetch_safe(git)


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ("local-only", "phase/local is not on origin"),
        ("ahead", "phase/shared has commits that origin does not have"),
        ("worktree", "phase/shared is checked out in a worktree"),
    ],
)
def test_fetch_check_refuses_branches_that_fetch_would_overwrite(
    fetch_checkout: tuple[Deployment, Git, Git], tmp_path: Path, change: str, problem: str
) -> None:
    deployment, git, _origin = fetch_checkout
    if change == "local-only":
        git.text("branch", "phase/local")
    elif change == "ahead":
        git.text("switch", "phase/shared")
        commit(git, "Unpushed work")
        git.text("switch", "--detach")
    else:
        git.text("worktree", "add", str(tmp_path / "phase-worktree"), "phase/shared")
    with pytest.raises(DeployError, match="Push or delete these branches first") as error:
        deployment.check_fetch_safe(git)
    assert problem in str(error.value)


def test_fetch_check_refuses_an_attached_head(
    fetch_checkout: tuple[Deployment, Git, Git],
) -> None:
    deployment, git, _origin = fetch_checkout
    git.text("switch", "main")
    with pytest.raises(DeployError, match="git switch --detach"):
        deployment.check_fetch_safe(git)


def test_build_reports_a_missing_store_binding(tmp_path: Path) -> None:
    deployment = Deployment(tmp_path, tmp_path, tmp_path / "state", tmp_path / "units", 8765)
    (tmp_path / "state").mkdir()
    with pytest.raises(DeployError, match="Store binding is missing"):
        deployment.build(Git(tmp_path), "a" * 40)
    (tmp_path / "state" / "store").write_text(str(tmp_path / "gone"), encoding="utf-8")
    with pytest.raises(DeployError, match="Bound Canon store is missing"):
        deployment.build(Git(tmp_path), "a" * 40)


@pytest.mark.parametrize("extras", [(), ("--extra", "turso")], ids=["sqlite", "turso"])
def test_build_installs_dependencies_for_the_bound_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, extras: tuple[str, ...]
) -> None:
    source = tmp_path / "source"
    source.mkdir()
    state = tmp_path / "state"
    state.mkdir()
    store = source / ".canon"
    store.mkdir()
    (state / "store").write_text(str(store), encoding="utf-8")
    if extras:
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.delenv("CANON_TURSO_AUTH_TOKEN", raising=False)
        (store / "store-binding.json").write_text('{"store": "global"}', encoding="utf-8")
        data = tmp_path / ".canon" / source.name
        data.mkdir(parents=True)
        (data / "remote.json").write_text(
            '{"backend": "turso", "sync_url": "libsql://example.com"}', encoding="utf-8"
        )
    deployment = Deployment(source, source, state, tmp_path / "units", 8765)
    uv_calls: list[tuple[str, ...]] = []

    def add_detached_worktree(_git: Git, path: Path | str, _revision: str) -> None:
        frontend = Path(path) / "dashboard" / "frontend" / "dist"
        frontend.mkdir(parents=True)

    def git_text(_git: Git, *_args: str) -> str:
        return ""

    def tool_run(_tool: object, *args: str) -> str:
        if args and args[0] in {"sync", "build", "pip"}:
            uv_calls.append(args)
        if args[:2] == ("build", "--wheel"):
            out = Path(args[args.index("--out-dir") + 1])
            out.mkdir(parents=True, exist_ok=True)
            (out / "orchestra-0.1.0-py3-none-any.whl").write_bytes(b"wheel")
        return ""

    monkeypatch.setattr(Git, "add_detached_worktree", add_detached_worktree)
    monkeypatch.setattr(Git, "text", git_text)
    monkeypatch.setattr(deploy.Npm, "run", tool_run)
    monkeypatch.setattr(deploy.Uv, "run", tool_run)

    release = deployment.build(Git(source), "a" * 40)
    assert release.startswith(f"{'a' * 40}-")
    assert [args for args in uv_calls if args[0] == "sync"] == [
        ("sync", "--locked", "--no-dev", "--no-install-project", *extras)
    ]


def test_rollback_requires_a_previous_release(local_deployment: tuple[Deployment, Git]) -> None:
    deployment, _ = local_deployment
    deployment.update()
    with pytest.raises(DeployError, match="No previous dashboard release"):
        deployment.rollback()
    assert not (deployment.state / "paused").exists()


@pytest.mark.parametrize("recovery_fails", [False, True])
def test_rollback_reports_activation_and_recovery_failures(
    local_deployment: tuple[Deployment, Git], monkeypatch: pytest.MonkeyPatch, recovery_fails: bool
) -> None:
    deployment, origin = local_deployment
    deployment.update()
    commit(origin, "Next release")
    deployment.update()
    releases = deployment.releases()

    def control(target: Deployment, *args: str) -> str:
        if target.live.resolve().name == releases.previous:
            raise DeployError("rollback target failed")
        if recovery_fails:
            raise DeployError("original service failed")
        return ""

    monkeypatch.setattr(Deployment, "control", control)
    match = "Recovery also failed: original service failed" if recovery_fails else "Restored"
    with pytest.raises(DeployError, match=f"rollback target failed.*{match}"):
        deployment.rollback()
    assert deployment.live.resolve().name == releases.current
    assert deployment.releases() == releases
    assert (deployment.state / "paused").is_file()


def test_update_recovers_an_interrupted_switch(local_deployment: tuple[Deployment, Git]) -> None:
    deployment, origin = local_deployment
    deployment.update()
    initial = deployment.releases()
    interrupted = f"{commit(origin, 'Interrupted')}-candidate"
    directory = deployment.state / "versions" / interrupted
    directory.mkdir()
    deployment.set_live(interrupted)
    origin.text("reset", "--hard", initial.current.split("-", 1)[0])

    deployment.update()

    assert deployment.live.resolve().name == initial.current
    assert deployment.releases() == initial
    assert not directory.exists()


def test_automatic_update_skips_when_paused(
    local_deployment: tuple[Deployment, Git], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    deployment, _ = local_deployment
    state = tmp_path / "state" / "orchestra" / "dashboard" / "8765"
    state.mkdir(parents=True)
    (state / "paused").touch()
    (state / "last-update").write_text("rollback succeeded", encoding="utf-8")
    launcher = deployment.source / "dashboard" / "deployment" / "__main__.py"
    monkeypatch.setattr(deploy, "__file__", str(launcher))
    monkeypatch.setattr(sys, "argv", ["deploy", "update", "--automatic"])
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))

    assert deploy.main() == 0
    assert (state / "last-update").read_text(encoding="utf-8") == "rollback succeeded"


@pytest.mark.parametrize("content", ["truncated\n", "../outside\n\n"])
def test_update_refuses_a_corrupt_release_manifest(
    local_deployment: tuple[Deployment, Git], content: str
) -> None:
    deployment, _ = local_deployment
    (deployment.state / "releases").write_text(content, encoding="utf-8")
    with pytest.raises(DeployError, match="Invalid releases manifest"):
        deployment.update()
    assert not deployment.live.exists()


def test_automatic_update_skips_a_failed_commit_until_main_moves(
    local_deployment: tuple[Deployment, Git], monkeypatch: pytest.MonkeyPatch
) -> None:
    deployment, origin = local_deployment
    deployment.update()
    failing = commit(origin, "Broken release")

    def fail_build(target: Deployment, git_client: Git, sha: str) -> str:
        raise DeployError(f"cannot build {sha}")

    with monkeypatch.context() as patch:
        patch.setattr(Deployment, "build", fail_build)
        with pytest.raises(DeployError, match=failing):
            deployment.update(automatic=True)
        deployment.update(automatic=True)
        with pytest.raises(DeployError, match=failing):
            deployment.update()

    fixed = commit(origin, "Fixed release")
    deployment.update(automatic=True)
    assert deployment.releases().current == f"{fixed}-candidate"
    assert not (deployment.state / "failed-commit").exists()


def test_probe_candidate_checks_the_running_frontend_and_work_api(tmp_path: Path) -> None:
    release = f"{'a' * 40}-candidate"
    launcher = tmp_path / "versions" / release / "bin" / "python"
    launcher.parent.mkdir(parents=True)
    requests = tmp_path / "requests"
    (tmp_path / "store").write_text(str(requests), encoding="utf-8")
    launcher.write_text(
        f"""#!{sys.executable}
import http.server
import json
import os
from pathlib import Path
import sys

class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = {{
            "/release.json": json.dumps({{"release": {release!r}, "commit": {release[:40]!r}}}),
            "/": '<div id="app"></div>',
            "/api/hub": '{{"active_phases": []}}',
        }}[self.path]
        with Path(os.environ["CANON_STORE"]).open("a") as calls:
            calls.write(self.path + "\\n")
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body.encode())

with http.server.HTTPServer(("127.0.0.1", int(sys.argv[-1])), Handler) as server:
    server.serve_forever()
""",
        encoding="utf-8",
    )
    launcher.chmod(0o755)

    Deployment(tmp_path, tmp_path, tmp_path, tmp_path, 8765).probe_candidate(release)

    assert requests.read_text(encoding="utf-8").splitlines() == ["/release.json", "/", "/api/hub"]
