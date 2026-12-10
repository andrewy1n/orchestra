from pathlib import Path

import pytest

from dashboard.deploy import DeployError, Deployment, Releases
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

    def ready(target: Deployment, release: str) -> bool:
        return target.live.resolve().name == release

    def control(target: Deployment, *args: str) -> str:
        assert args[-1] == target.service
        return ""

    monkeypatch.setattr(Deployment, "build", build)
    monkeypatch.setattr(Deployment, "probe_candidate", probe_candidate)
    monkeypatch.setattr(Deployment, "ready", ready)
    monkeypatch.setattr(Deployment, "control", control)
    return deployment, git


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
    tmp_path: Path, store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "project with spaces"
    store.rename(project)
    source = tmp_path / "source"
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
    assert calls == [
        ("daemon-reload",),
        ("update",),
        ("enable", deployment.service),
        ("enable", "--now", deployment.timer),
    ]
