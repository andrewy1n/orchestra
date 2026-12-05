from __future__ import annotations

from pathlib import Path

import pytest
from test_sarif_checks import GONE, Project, _only, _report

from orchestra.conductor.verification.levels import run_trigger
from orchestra.conductor.verification.levels.edit import run_edit


@pytest.fixture()
def project(tmp_path: Path) -> Project:
    return Project(tmp_path)


def test_scoped_run_without_a_files_placeholder_is_a_full_scan(project: Project) -> None:
    project.report.write_text(_report(1), encoding="utf-8")
    project.hold(_report(1), GONE)
    project.configure(project.emit(1), trigger="commit", scope="src/**")
    outcome = _only(run_trigger(project.root, "commit", "", base=None, changed_paths=("src/a.py",)))
    assert outcome.status == "pass"
    assert outcome.stale_baseline == ("gone-a:1", "gone-b:1")
    assert project.kept.exists()


def test_edit_run_without_a_files_placeholder_is_a_full_scan(project: Project) -> None:
    project.configure(project.emit(), trigger="edit")
    (project.root / "a.py").write_text("print(1)\n", encoding="utf-8")
    assert _only(run_edit(project.root, Path("a.py"))).status == "pass"
    assert project.kept.exists()
