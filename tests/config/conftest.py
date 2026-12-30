from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch, tmp_path):
    home = tmp_path / "conftest-home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    for name in (
        "CANON_STORE",
        "CANON_READONLY",
        "CANON_SCHEMA_PATH",
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_COMMON_DIR",
    ):
        monkeypatch.delenv(name, raising=False)
