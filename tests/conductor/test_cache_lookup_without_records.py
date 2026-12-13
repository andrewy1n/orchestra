from __future__ import annotations

import json
from pathlib import Path

import pytest

from orchestra.canon.workspace import StoreNotReady
from orchestra.conductor.verification.levels.cache_lookup import store_cache_lookup


@pytest.mark.parametrize("in_job", [False, True])
def test_cache_lookup_misses_on_a_config_only_store_and_creates_no_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, in_job: bool
) -> None:
    store = tmp_path / "project" / ".canon"
    store.mkdir(parents=True)
    (store / "config.json").write_text(
        json.dumps({"format": "canon/1", "schemas": {}, "settings": {}}), encoding="utf-8"
    )
    if in_job:
        monkeypatch.setenv("ORCHESTRA_JOB", "1")

    lookup = store_cache_lookup(store.parent, store.parent, "phase", "phase-verify")

    assert lookup("ruff-check") == []
    assert not (store / "canon.db").exists()


def test_cache_lookup_fails_when_the_pinned_path_holds_no_store(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()

    lookup = store_cache_lookup(empty, empty, "phase", "phase-verify")

    with pytest.raises(StoreNotReady):
        lookup("ruff-check")
