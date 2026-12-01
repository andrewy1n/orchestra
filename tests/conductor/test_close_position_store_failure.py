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
    real_list = Project.list

    def failing_list(self: Project, record_type: str) -> list[Record]:
        if record_type == "score:position":
            raise StoreError("injected position read failure")
        return real_list(self, record_type)

    monkeypatch.setattr(Project, "list", failing_list)

    with pytest.raises(StoreError, match="injected position read failure"):
        landed.close(landed.states("MERGED"))
