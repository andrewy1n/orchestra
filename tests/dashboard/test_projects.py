from __future__ import annotations

from functools import partial
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from canon_support import make_project
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dashboard.backend.artifact import SANDBOX_HEADERS
from dashboard.backend.server import __main__ as server_main
from dashboard.backend.server.app import create_app
from dashboard.backend.server.projects import ProjectApps, list_projects
from orchestra.canon.backend import open_backend
from orchestra.canon.project import Project, open_store
from orchestra.canon.registry import add_project, registry_path, remove_project
from orchestra.canon.sync import init_store
from orchestra.canon.workspace import StoreNotReady
from orchestra.tools.git import Git


class World:
    def __init__(self, root: Path) -> None:
        self.launch = _project(root / "alpha")
        self.other = _project(root / "beta")
        self.built: list[Path] = []
        self.client = TestClient(
            ProjectApps(self.launch, self.build(self.launch), self.build),
            base_url="http://localhost",
            client=("127.0.0.1", 12345),
        )

    def build(self, project: Project) -> FastAPI:
        self.built.append(project.project_root)
        return create_app(project, read_projects=partial(list_projects, self.launch))

    def efforts(self, prefix: str) -> list[str]:
        response = self.client.get(f"{prefix}/api/snapshot")
        assert response.status_code == 200, response.text
        return [row["effort"] for row in response.json()["efforts"]]


def _project(root: Path) -> Project:
    project = make_project(root)
    project.create(
        record_type="score:effort",
        subject=f"{root.name}-effort",
        payload={"goal": root.name, "kind": "deliver"},
    )
    return project


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    for name in ("CANON_STORE", "ORCHESTRA_STORE", "CANON_READONLY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return World(tmp_path)


def test_each_project_path_reads_its_own_store(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    add_project(world.launch.project_root)
    add_project(world.other.project_root)
    monkeypatch.setenv("CANON_STORE", str(world.launch.store_path))
    assert world.efforts("") == ["alpha-effort"]
    assert world.efforts("/p/beta") == ["beta-effort"]
    assert world.efforts("/p/alpha") == ["alpha-effort"]
    assert world.efforts("") == ["alpha-effort"]
    assert world.built == [world.launch.project_root, world.other.project_root]


def test_a_registered_checkout_keeps_its_own_root_when_launched_from_its_worktree(
    world: World, tmp_path: Path
) -> None:
    root = world.other.project_root
    (root / ".canon" / "store-binding.json").write_text('{"store": "global"}')
    init_store(open_backend(root / ".canon"), ["score"])
    git = Git(root)
    git.text("add", "-A")
    git.text("commit", "-qm", "bind the global store")
    git.text("worktree", "add", "-q", str(tmp_path / "tree"))
    add_project(root)
    launch = open_store(tmp_path / "tree")
    built: list[Path] = []

    def build(project: Project) -> FastAPI:
        built.append(project.project_root)
        return create_app(project)

    client = TestClient(ProjectApps(launch, build(launch), build))
    assert [row.launch for row in list_projects(launch).root] == [True]
    assert client.get("/p/beta/api/snapshot").status_code == 200
    assert built == [tmp_path / "tree", root]


def test_a_write_reaches_only_the_project_in_the_path(world: World) -> None:
    add_project(world.other.project_root)
    before = world.launch.change_token()
    for project in (world.launch, world.other):
        project.create(
            record_type="composer:idea",
            subject="shared-subject",
            payload={
                "effort": f"{project.project_root.name}-effort",
                "status": "open",
                "kind": "deliver",
                "source": "chat",
            },
            body="Same subject in both stores.",
        )
    launched = world.launch.change_token()
    assert launched != before
    idea = world.other.resolve("composer:idea", "shared-subject")
    response = world.client.post(
        f"/p/beta/api/ideas/{idea['subject']}/dismiss",
        json={"reason": "wont-do"},
        headers={"origin": "http://localhost"},
    )
    assert response.status_code == 200, response.text
    assert world.launch.change_token() == launched
    assert world.other.get(idea["id"])["revision"] != idea["revision"]


def test_an_unregistered_launch_project_is_listed_first(world: World) -> None:
    add_project(world.other.project_root, name="Beta")
    rows = world.client.get("/api/projects").json()
    assert [(row["id"], row["name"], row["launch"]) for row in rows] == [
        (None, "alpha", True),
        ("beta", "Beta", False),
    ]


def test_a_broken_project_reports_its_error_and_the_others_still_work(world: World) -> None:
    add_project(world.launch.project_root)
    add_project(world.other.project_root)
    world.other.project_root.rename(world.other.project_root.with_name("moved"))
    rows = {row["id"]: row for row in world.client.get("/api/projects").json()}
    assert rows["alpha"]["error"] == ""
    assert "missing" in rows["beta"]["error"]
    response = world.client.get("/p/beta/api/snapshot")
    assert response.status_code == 503
    assert "missing" in response.json()["error"]
    assert world.efforts("") == ["alpha-effort"]


def test_projects_added_and_removed_while_the_server_runs(world: World) -> None:
    assert world.client.get("/p/beta/api/snapshot").status_code == 404
    add_project(world.other.project_root)
    assert world.efforts("/p/beta") == ["beta-effort"]
    remove_project("beta")
    assert world.client.get("/p/beta/api/snapshot").status_code == 404


def test_a_damaged_registry_does_not_stop_the_launch_project(world: World) -> None:
    registry_path().parent.mkdir(parents=True, exist_ok=True)
    registry_path().write_text("{")
    assert world.client.get("/api/projects").status_code == 500
    assert world.client.get("/p/beta/api/snapshot").status_code == 500
    assert world.efforts("") == ["alpha-effort"]


def test_project_paths_serve_the_same_page(world: World) -> None:
    page = world.client.get("/")
    for path in ("/p/beta", "/p/beta/"):
        response = world.client.get(path, follow_redirects=False)
        assert response.status_code == 200
        assert response.text == page.text
        assert (
            response.headers["content-security-policy"] == page.headers["content-security-policy"]
        )


def test_artifact_content_stays_sandboxed_under_a_project_path(world: World) -> None:
    add_project(world.other.project_root)
    response = world.client.get("/p/beta/api/artifacts/content", params={"revision": "missing"})
    for name, value in SANDBOX_HEADERS.items():
        assert response.headers[name] == value


def test_launch_outside_a_repo_opens_the_first_project_that_works(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.chdir(empty)
    with pytest.raises(StoreNotReady):
        server_main.launch_project()
    add_project(world.launch.project_root)
    add_project(world.other.project_root)
    world.launch.project_root.rename(tmp_path / "moved")
    assert server_main.launch_project().project_root == world.other.project_root
