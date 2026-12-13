from __future__ import annotations

import json
from pathlib import Path

import pytest

from orchestra.canon.workspace import Access, StoreNotReady, Workspace


@pytest.fixture
def config_only(tmp_path: Path) -> Path:
    store = tmp_path / "project" / ".canon"
    store.mkdir(parents=True)
    (store / "config.json").write_text(
        json.dumps({"format": "canon/1", "schemas": {}, "settings": {}}), encoding="utf-8"
    )
    return store


@pytest.mark.parametrize("in_job", [False, True])
def test_read_access_to_a_config_only_pinned_store_creates_no_database(
    config_only: Path, monkeypatch: pytest.MonkeyPatch, in_job: bool
) -> None:
    if in_job:
        monkeypatch.setenv("ORCHESTRA_JOB", "1")
    workspace = Workspace.resolve(config_only.parent, config_only.parent, Access.READ)

    assert workspace.pinned_without_records
    with pytest.raises(StoreNotReady):
        workspace.open()
    assert not (config_only / "canon.db").exists()


def test_write_access_to_a_config_only_pinned_store_creates_the_database(
    config_only: Path,
) -> None:
    workspace = Workspace.resolve(config_only.parent, config_only.parent, Access.WRITE)

    workspace.open()
    assert (config_only / "canon.db").is_file()


def test_a_pinned_path_with_no_store_fails_instead_of_reading_no_records(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    workspace = Workspace.resolve(empty, empty, Access.READ)

    assert not workspace.pinned_without_records
    with pytest.raises(StoreNotReady):
        workspace.open()
