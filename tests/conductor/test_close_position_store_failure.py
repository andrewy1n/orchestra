from __future__ import annotations

from pathlib import Path

import pytest
from conductor_support import make_landed

from orchestra.canon.errors import StoreError
from orchestra.canon.project import Project
from orchestra.canon.types import Record


def test_close_phase_surfaces_store_failure_reading_positions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    landed = make_landed(tmp_path)
    real_find = Project.find

    def failing_find(self: Project, record_type: str, subject: str) -> Record | None:
        if record_type == "score:position":
            raise StoreError("injected position read failure")
        return real_find(self, record_type, subject)

    monkeypatch.setattr(Project, "find", failing_find)

    with pytest.raises(StoreError, match="injected position read failure"):
        landed.close(landed.states("MERGED"))
