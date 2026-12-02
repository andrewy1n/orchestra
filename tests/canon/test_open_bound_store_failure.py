from __future__ import annotations

import json
from pathlib import Path

import pytest

from orchestra.canon.config import new_config
from orchestra.canon.errors import StoreError
from orchestra.canon.modules import discover
from orchestra.canon.project import open_store


def _global_bound_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CANON_STORE", raising=False)
    root = tmp_path / "repo"
    metadata = root / ".canon"
    metadata.mkdir(parents=True)
    (metadata / "store-binding.json").write_text('{"store":"global"}\n', encoding="utf-8")
    installed = discover()
    config = new_config({name: installed[name].version for name in ("score", "conductor")})
    config_text = json.dumps(config)
    store = home / ".canon" / root.name
    store.mkdir(parents=True)
    (store / "config.json").write_text(config_text, encoding="utf-8")
    (metadata / "config.json").write_text(config_text, encoding="utf-8")
    return root


def test_open_store_surfaces_store_failure_for_corrupt_global_bound_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _global_bound_repo(tmp_path, monkeypatch)
    (root / ".canon" / "config.json").write_text("{not json", encoding="utf-8")

    with pytest.raises(StoreError):
        open_store(root)
