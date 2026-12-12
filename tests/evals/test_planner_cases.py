from __future__ import annotations

import json
from pathlib import Path

import pytest

from evals.planner.__main__ import main
from evals.planner.cases import Calibration, CaseSetError, Deviation, load_case_set
from orchestra.tools import run_subprocess


def _write_case(directory: Path, case_id: str, *, cause: str = "A", empty: bool = False) -> Path:
    folder = directory / case_id
    folder.mkdir()
    metadata = {
        "phase": "sample-phase",
        "plan_time": "2026-01-01T00:00:00Z",
        "base_revision": "abc123",
        "deviations": [] if empty else [{"id": "d1", "text": "Fix the plan", "cause": cause}],
    }
    (folder / "case.json").write_text(json.dumps(metadata))
    (folder / "records.json").write_text("[]")
    (folder / "blueprint.md").write_text("# Blueprint\n")
    (folder / "calibration.json").write_text('{"d1": "Include the missing check."}')
    return folder


def test_valid_case_set(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    second_folder = _write_case(tmp_path, "second", cause="C")
    (second_folder / "calibration.json").write_text(
        json.dumps({"d1": {"addendum": "Check earlier.", "label": "not_prevented"}})
    )
    folder = _write_case(tmp_path, "first", cause="B")

    first, second = load_case_set(tmp_path)
    assert (first.id, second.id) == ("first", "second")
    assert first.phase == "sample-phase"
    assert first.plan_time == "2026-01-01T00:00:00Z"
    assert first.base_revision == "abc123"
    assert first.deviations == (Deviation("d1", "Fix the plan", "B"),)
    assert first.records == folder / "records.json"
    assert first.blueprint == folder / "blueprint.md"
    assert first.calibration == {"d1": Calibration("Include the missing check.", "prevented")}
    assert second.calibration == {"d1": Calibration("Check earlier.", "not_prevented")}
    assert (
        main(["validate", "--cases", str(tmp_path)], run=run_subprocess, confirm=lambda _: False)
        == 0
    )
    assert capsys.readouterr().out == "2 cases valid\n"


def test_all_case_problems_are_reported(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    missing = _write_case(tmp_path, "missing-files")
    (missing / "case.json").unlink()
    (missing / "records.json").unlink()
    (missing / "blueprint.md").unlink()
    (missing / "calibration.json").unlink()
    _write_case(tmp_path, "bad-cause", cause="D")
    (_write_case(tmp_path, "no-addendum") / "calibration.json").write_text("{}")
    _write_case(tmp_path, "empty-deviations", empty=True)
    _write_case(tmp_path, "valid-case")

    with pytest.raises(CaseSetError) as raised:
        load_case_set(tmp_path)
    assert set(raised.value.errors) == {
        "missing-files: missing case.json",
        "missing-files: missing records.json",
        "missing-files: missing blueprint.md",
        "missing-files: missing calibration.json",
        "bad-cause: deviation d1: unknown cause 'D'",
        "no-addendum: deviation d1: missing calibration addendum",
        "empty-deviations: deviations must be a nonempty list",
    }
    assert (
        main(["validate", "--cases", str(tmp_path)], run=run_subprocess, confirm=lambda _: False)
        == 1
    )
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.splitlines() == raised.value.errors


def test_duplicate_deviation_ids_are_rejected(tmp_path: Path) -> None:
    folder = _write_case(tmp_path, "duplicate-id")
    metadata = json.loads((folder / "case.json").read_text())
    metadata["deviations"].append(dict(metadata["deviations"][0]))
    (folder / "case.json").write_text(json.dumps(metadata))

    with pytest.raises(CaseSetError, match="duplicate deviation id"):
        load_case_set(tmp_path)
