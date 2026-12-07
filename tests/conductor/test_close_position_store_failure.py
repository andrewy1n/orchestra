from __future__ import annotations

from pathlib import Path

import pytest
from conductor_support import make_landed

from orchestra.canon.errors import StoreError
from orchestra.canon.project import Project
from orchestra.canon.types import Record


def test_close_does_not_read_score_position(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    landed = make_landed(tmp_path)
    real_find = Project.find

    def failing_find(self: Project, record_type: str, subject: str) -> Record | None:
        if record_type == "score:position":
            raise StoreError("injected position read failure")
        return real_find(self, record_type, subject)

    monkeypatch.setattr(Project, "find", failing_find)

    result = landed.close(landed.states("MERGED"))

    assert result.ready
    phases = [
        record
        for record in landed.project.records()
        if record["record_type"] == "score:phase" and record["subject"] == "p1"
    ]
    assert len(phases) == 1
    assert phases[0]["lifecycle_state"] == "done"
