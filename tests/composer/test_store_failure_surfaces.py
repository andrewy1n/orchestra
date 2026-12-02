from __future__ import annotations

from pathlib import Path

import pytest
from canon_support import create, make_project

from orchestra.canon.errors import StoreError
from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.composer.idea import capture
from orchestra.composer.placement import place


def _fail_list(monkeypatch: pytest.MonkeyPatch, failing_type: str) -> None:
    real_find = Project.find

    def failing_find(self: Project, record_type: str, subject: str) -> Record | None:
        if record_type == failing_type:
            raise StoreError("injected read failure")
        return real_find(self, record_type, subject)

    monkeypatch.setattr(Project, "find", failing_find)


def _ideas(project: Project) -> list[Record]:
    return [r for r in project.records() if r["record_type"] == "composer:idea"]


def _placements(project: Project) -> list[Record]:
    return [r for r in project.records() if r["record_type"] == "composer:placement"]


def test_capture_surfaces_store_failure_instead_of_creating_a_duplicate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = make_project(tmp_path / "repo")
    capture(project, "Same title", kind="deliver")
    _fail_list(monkeypatch, "composer:idea")

    with pytest.raises(StoreError, match="injected read failure"):
        capture(project, "Same title", kind="deliver")

    assert len(_ideas(project)) == 1


def test_place_surfaces_store_failure_instead_of_creating_a_placement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = make_project(tmp_path / "repo")
    create(project, "composer:area", "dash", {"title": "Dashboard"}, "## Scope\n\nx")
    create(project, "score:effort", "eff", {"goal": "g", "kind": "deliver"})
    _fail_list(monkeypatch, "composer:placement")

    with pytest.raises(StoreError, match="injected read failure"):
        place(project, "eff", "dash")

    assert _placements(project) == []
