from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from canon_support import make_project, seed_effort

from orchestra.canon.project import Project
from tests.interfaces.interfaces_support import (
    build_blueprint_wave_world,
    build_deliver_world,
    build_landing_world,
    build_world,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module", autouse=True)
def isolated_home(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    home = tmp_path_factory.mktemp("home")
    patch = pytest.MonkeyPatch()
    patch.setenv("HOME", str(home))
    yield home
    patch.undo()


@pytest.fixture(autouse=True)
def isolated_environment(
    isolated_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ORCHESTRA_BASELINE_DIR", str(tmp_path / "baselines"))
    monkeypatch.delenv("CANON_STORE", raising=False)


@pytest.fixture(scope="module")
def shared_world(isolated_home: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_world(tmp_path_factory.mktemp("shared"))


@pytest.fixture
def fresh_world(isolated_home: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_world(tmp_path_factory.mktemp("fresh"))


@pytest.fixture
def wave_world(isolated_home: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_world(tmp_path_factory.mktemp("wave"), wave_started=True)


@pytest.fixture
def landing_world(isolated_home: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_landing_world(tmp_path_factory.mktemp("landing"))


@pytest.fixture
def blueprint_wave_world(isolated_home: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_blueprint_wave_world(tmp_path_factory.mktemp("blueprint_wave"))


@pytest.fixture
def blueprint_landing_world(isolated_home: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_landing_world(tmp_path_factory.mktemp("blueprint_landing"), blueprint=True)


@pytest.fixture
def deliver_world(isolated_home: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_deliver_world(tmp_path_factory.mktemp("deliver"))


@pytest.fixture
def bare_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("bare")


@pytest.fixture
def repo(tmp_path: Path) -> Project:
    project = make_project(tmp_path / "repo")
    seed_effort(project, "alpha")
    return project
