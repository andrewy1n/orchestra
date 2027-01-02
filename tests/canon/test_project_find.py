from pathlib import Path

import pytest

from orchestra.canon.errors import StoreError
from orchestra.canon.project import Project
from tests.canon_support import create, make_project


def seed(tmp_path: Path) -> Project:
    project = make_project(tmp_path / "repo")
    create(project, "score:effort", "eff", {"goal": "g", "kind": "deliver"})
    return project


def test_find_returns_the_record_with_the_subject(tmp_path: Path) -> None:
    found = seed(tmp_path).find("score:effort", "eff")
    assert found is not None
    assert found["subject"] == "eff"


def test_find_returns_none_when_the_subject_is_absent(tmp_path: Path) -> None:
    assert seed(tmp_path).find("score:effort", "other") is None


def test_find_raises_on_an_unknown_record_type(tmp_path: Path) -> None:
    with pytest.raises(StoreError):
        seed(tmp_path).find("score:nothing", "eff")


def test_resolve_still_raises_when_the_subject_is_absent(tmp_path: Path) -> None:
    with pytest.raises(StoreError, match="unknown record"):
        seed(tmp_path).resolve("score:effort", "other")
