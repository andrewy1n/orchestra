from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from canon_support import create
from test_metrics_phases import _phase, _row, _world

from orchestra.canon.project import Project, open_store
from orchestra.metrics.ops import count_operations
from orchestra.metrics.phases import build_phase_rows


def _run(
    project: Project, subject: str, result: str, method: str = "check", criterion: str = ""
) -> None:
    create(
        project,
        "tuner:check-run",
        subject,
        {
            "phase": "p",
            "criterion_id": criterion or subject,
            "revision": "abc",
            "result": result,
            "effort": "ef",
            "method": method,
            "signed_by": "",
        },
        "ok",
    )


def test_review_rounds_count_review_check_runs_of_the_phase(tmp_path: Path) -> None:
    project = _world(tmp_path)
    _phase(project, "ph-a", "ef")
    _phase(project, "ph-b", "ef")
    _run(project, "ph-a-review", "fail", "review")
    _run(project, "other-review", "pass", "review", criterion="ph-a-review")
    _run(project, "ph-a-c1", "pass", "check")
    _run(project, "ph-a-ad-hoc", "pass", "review", criterion="other-review")
    _run(project, "ph-b-review", "pass", "review")
    rows = build_phase_rows(tmp_path)
    assert _row(rows, "ph-a").review_rounds == 2
    assert _row(rows, "ph-b").review_rounds == 1


def test_review_rounds_are_zero_without_review_check_runs(tmp_path: Path) -> None:
    project = _world(tmp_path)
    _phase(project, "ph-a", "ef")
    _run(project, "ph-a-c1", "pass", "check")
    assert _row(build_phase_rows(tmp_path), "ph-a").review_rounds == 0


def test_failed_check_runs_count_fail_results_of_the_phase(tmp_path: Path) -> None:
    project = _world(tmp_path)
    _phase(project, "ph-a", "ef")
    _phase(project, "ph-b", "ef")
    _run(project, "ph-a-c1", "fail")
    _run(project, "ph-a-c2", "fail")
    _run(project, "ph-a-c3", "pass")
    _run(project, "ph-a-c4", "blocked")
    _run(project, "ph-b-c1", "fail")
    rows = build_phase_rows(tmp_path)
    assert _row(rows, "ph-a").failed_check_runs == 2
    assert _row(rows, "ph-b").failed_check_runs == 1


def test_human_decisions_are_zero_without_human_records(tmp_path: Path) -> None:
    project = _world(tmp_path)
    _phase(project, "ph-a", "ef")
    assert _row(build_phase_rows(tmp_path), "ph-a").human_decisions == 0


def test_repairs_by_cause_is_empty_without_repair_links(tmp_path: Path) -> None:
    project = _world(tmp_path)
    _phase(project, "ph-a", "ef")
    assert _row(build_phase_rows(tmp_path), "ph-a").repairs_by_cause == {}


def test_operations_per_task_equals_operations_over_tasks(tmp_path: Path) -> None:
    project = _world(tmp_path)
    _phase(project, "ph-a", "ef", tasks=2)
    counts, tasks = count_operations(open_store(tmp_path, read_only=True), "ph-a")
    row = _row(build_phase_rows(tmp_path), "ph-a")
    assert tasks == 2
    assert row.operations_per_task == sum(counts.values()) / tasks


def test_operations_per_task_is_null_with_reason_when_the_phase_has_no_tasks(
    tmp_path: Path,
) -> None:
    project = _world(tmp_path)
    _phase(project, "ph-a", "ef", tasks=0)
    row = _row(build_phase_rows(tmp_path), "ph-a")
    assert row.operations_per_task is None
    assert row.missing["operations_per_task"]
