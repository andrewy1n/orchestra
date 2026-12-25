from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from test_metrics_phases import Clock, _check_run, _landing, _phase, _world

from orchestra.canon.errors import StoreError
from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.cli import main
from orchestra.metrics.compare import Cell, Comparison, compare_phases, render_text

RANKING_WORDS = re.compile(
    r"\b(better|worse|faster|slower|improved|improvement|regressed|regression|win|wins|lose|loses)\b",
    re.IGNORECASE,
)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    return Clock(monkeypatch)


def _land(
    project: Project,
    clock: Clock,
    name: str,
    day: int,
    *,
    weight: str | None = "light",
    tasks: int = 1,
    checks: int = 0,
) -> None:
    clock.at("2026-11-01T00:00:00+00:00")
    _phase(project, name, "ef", weight=weight, tasks=tasks)
    for _ in range(checks):
        _check_run(project, name, "ef")
    clock.at(f"2026-11-{day:02d}T00:00:00+00:00")
    _landing(project, name)


def _world_with_boundary(tmp_path: Path, clock: Clock) -> Project:
    project = _world(tmp_path)
    _land(project, clock, "ph-boundary", 10)
    return project


def _column(comparison: Comparison, side: str, weight: str, column: str) -> Cell:
    return comparison["sides"][side]["weights"][weight]["columns"][column]


def test_median_and_sample_size_for_each_side_and_weight(tmp_path: Path, clock: Clock) -> None:
    project = _world_with_boundary(tmp_path, clock)
    _land(project, clock, "b1", 2, weight="light", tasks=1)
    _land(project, clock, "b2", 3, weight="light", tasks=3)
    _land(project, clock, "b3", 4, weight="light", tasks=8)
    _land(project, clock, "b4", 5, weight="full", tasks=4)
    _land(project, clock, "a1", 12, weight="light", tasks=10)
    _land(project, clock, "a2", 13, weight="light", tasks=20)
    comparison = compare_phases(tmp_path, "ph-boundary")
    assert _column(comparison, "before", "light", "tasks") == {"median": 3, "max": 8, "n": 3}
    assert _column(comparison, "before", "full", "tasks") == {"median": 4, "max": 4, "n": 1}
    assert _column(comparison, "after", "light", "tasks") == {"median": 15, "max": 20, "n": 2}
    assert "full" not in comparison["sides"]["after"]["weights"]


def test_median_and_sample_size_exclude_the_boundary_phase(tmp_path: Path, clock: Clock) -> None:
    project = _world_with_boundary(tmp_path, clock)
    _land(project, clock, "b1", 2, tasks=5)
    _land(project, clock, "a1", 12, tasks=7)
    comparison = compare_phases(tmp_path, "ph-boundary")
    assert _column(comparison, "before", "light", "tasks")["n"] == 1
    assert _column(comparison, "after", "light", "tasks")["n"] == 1


def test_elapsed_stays_out_when_requirements_live_on_the_phase(
    tmp_path: Path, clock: Clock
) -> None:
    project = _world_with_boundary(tmp_path, clock)
    _land(project, clock, "b1", 3)
    _land(project, clock, "b2", 5)
    _land(project, clock, "b3", 6)
    comparison = compare_phases(tmp_path, "ph-boundary")
    elapsed = _column(comparison, "before", "light", "elapsed_seconds")
    assert elapsed == {"median": None, "max": None, "n": 0}
    assert _column(comparison, "before", "light", "tasks")["n"] == 3


def test_median_and_sample_size_of_a_column_with_no_values_is_null_and_zero(
    tmp_path: Path, clock: Clock
) -> None:
    project = _world_with_boundary(tmp_path, clock)
    _land(project, clock, "b1", 3)
    comparison = compare_phases(tmp_path, "ph-boundary")
    assert _column(comparison, "before", "light", "elapsed_seconds") == {
        "median": None,
        "max": None,
        "n": 0,
    }


def test_median_and_sample_size_group_a_phase_without_weight_as_unrecorded(
    tmp_path: Path, clock: Clock
) -> None:
    project = _world_with_boundary(tmp_path, clock)
    _land(project, clock, "b1", 3, weight=None, tasks=6)
    comparison = compare_phases(tmp_path, "ph-boundary")
    assert _column(comparison, "before", "unrecorded", "tasks") == {"median": 6, "max": 6, "n": 1}


def test_median_and_sample_size_count_a_phase_without_landing_time_as_unplaced(
    tmp_path: Path, clock: Clock
) -> None:
    project = _world_with_boundary(tmp_path, clock)
    _land(project, clock, "b1", 3)
    clock.at("2026-11-02T00:00:00+00:00")
    _phase(project, "ph-nolanding", "ef", tasks=1)
    comparison = compare_phases(tmp_path, "ph-boundary")
    assert comparison["unplaced"] == 1
    assert _column(comparison, "before", "light", "tasks")["n"] == 1
    assert "light" not in comparison["sides"]["after"]["weights"]


def test_median_and_sample_size_appear_in_text_output(tmp_path: Path, clock: Clock) -> None:
    project = _world_with_boundary(tmp_path, clock)
    _land(project, clock, "b1", 3, tasks=4)
    text = render_text(compare_phases(tmp_path, "ph-boundary"))
    assert "before" in text and "after" in text
    assert "light" in text and "unplaced" in text
    assert "    tasks\t4\t4\t1" in text


def test_no_verdict_words_in_text_or_json_output(tmp_path: Path, clock: Clock) -> None:
    project = _world_with_boundary(tmp_path, clock)
    _land(project, clock, "b1", 3, tasks=9)
    _land(project, clock, "a1", 12, tasks=1)
    _land(project, clock, "a2", 13, weight=None, tasks=2)
    comparison = compare_phases(tmp_path, "ph-boundary")
    for output in (render_text(comparison), json.dumps(comparison)):
        assert RANKING_WORDS.search(output) is None


def test_no_verdict_between_sides_holds_when_one_side_is_clearly_lower(
    tmp_path: Path, clock: Clock
) -> None:
    project = _world_with_boundary(tmp_path, clock)
    _land(project, clock, "b1", 3, tasks=50)
    _land(project, clock, "a1", 12, tasks=1)
    text = render_text(compare_phases(tmp_path, "ph-boundary"))
    assert RANKING_WORDS.search(text) is None
    assert set(compare_phases(tmp_path, "ph-boundary")["sides"]) == {"before", "after"}


def test_cli_prints_a_table_for_each_side(
    tmp_path: Path, clock: Clock, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _world_with_boundary(tmp_path, clock)
    _land(project, clock, "b1", 3, tasks=4)
    assert main(["metrics", "compare", "ph-boundary", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "boundary\tph-boundary" in out
    assert "    tasks\t4\t4\t1" in out
    assert "unplaced\t0" in out


def test_cli_json_matches_the_comparison(
    tmp_path: Path, clock: Clock, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _world_with_boundary(tmp_path, clock)
    _land(project, clock, "b1", 3, tasks=4)
    _land(project, clock, "a1", 12, weight=None, tasks=2)
    assert main(["metrics", "compare", "ph-boundary", str(tmp_path), "--json"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed == json.loads(json.dumps(compare_phases(tmp_path, "ph-boundary")))
    assert "unrecorded" in printed["sides"]["after"]["weights"]


def test_cli_unknown_boundary_exits_non_zero_with_a_message(
    tmp_path: Path, clock: Clock, capsys: pytest.CaptureFixture[str]
) -> None:
    _world_with_boundary(tmp_path, clock)
    assert main(["metrics", "compare", "ph-missing", str(tmp_path)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "ph-missing" in captured.err


def test_cli_boundary_without_landing_time_exits_non_zero(
    tmp_path: Path, clock: Clock, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _world(tmp_path)
    _phase(project, "ph-nolanding", "ef")
    assert main(["metrics", "compare", "ph-nolanding", str(tmp_path)]) == 1
    assert "landing time" in capsys.readouterr().err


@pytest.mark.parametrize("command", [("compare", "ph-boundary"), ("phases",)])
def test_metrics_store_read_failure_keeps_message_and_exit_code(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: tuple[str, ...],
) -> None:
    _world(tmp_path)

    def unreadable(_project: Project) -> list[Record]:
        raise StoreError("cannot read metrics records")

    monkeypatch.setattr(Project, "records", unreadable)
    assert main(["metrics", *command, str(tmp_path)]) == 1
    captured = capsys.readouterr()
    assert captured.err == f"orchestra metrics {command[0]}: cannot read metrics records\n"
    assert captured.out == ""


def test_maximum_is_the_largest_value_of_a_column(tmp_path: Path, clock: Clock) -> None:
    project = _world_with_boundary(tmp_path, clock)
    for name, day, tasks in (("b1", 2, 9), ("b2", 3, 2), ("b3", 4, 5)):
        _land(project, clock, name, day, tasks=tasks)
    comparison = compare_phases(tmp_path, "ph-boundary")
    assert _column(comparison, "before", "light", "tasks") == {"median": 5, "max": 9, "n": 3}
    assert list(_column(comparison, "before", "light", "tasks")) == ["median", "max", "n"]


def test_text_output_prints_median_maximum_and_count_with_a_dash_for_no_values(
    tmp_path: Path, clock: Clock
) -> None:
    project = _world_with_boundary(tmp_path, clock)
    _land(project, clock, "b1", 2, tasks=4)
    _land(project, clock, "b2", 3, tasks=10)
    text = render_text(compare_phases(tmp_path, "ph-boundary"))
    assert "    tasks\t7.0\t10\t2" in text
    assert "    elapsed_seconds\t-\t-\t0" in text


def _land_after(project: Project, clock: Clock, names: dict[str, int]) -> None:
    for name, day in names.items():
        _land(project, clock, name, day, tasks=int(name[1:]))


def test_first_limits_the_later_side_to_the_earliest_landings(tmp_path: Path, clock: Clock) -> None:
    project = _world_with_boundary(tmp_path, clock)
    _land(project, clock, "b1", 3, tasks=1)
    _land_after(project, clock, {"a14": 14, "a12": 12, "a13": 13, "a15": 15})
    comparison = compare_phases(tmp_path, "ph-boundary", first=2)
    assert comparison.get("phases_after") == ["a12", "a13"]
    assert comparison["sides"]["after"]["phases"] == 2
    assert _column(comparison, "after", "light", "tasks") == {"median": 12.5, "max": 13, "n": 2}
    assert (
        comparison["sides"]["before"] == compare_phases(tmp_path, "ph-boundary")["sides"]["before"]
    )


def test_first_sorts_phases_that_landed_together_by_subject(tmp_path: Path, clock: Clock) -> None:
    project = _world_with_boundary(tmp_path, clock)
    _land_after(project, clock, {"a2": 12, "a1": 12, "a3": 12, "a0": 11})
    comparison = compare_phases(tmp_path, "ph-boundary", first=3)
    assert comparison.get("phases_after") == ["a0", "a1", "a2"]


def test_first_larger_than_the_later_side_keeps_every_later_phase(
    tmp_path: Path, clock: Clock
) -> None:
    project = _world_with_boundary(tmp_path, clock)
    _land_after(project, clock, {"a2": 12, "a1": 13})
    comparison = compare_phases(tmp_path, "ph-boundary", first=5)
    assert comparison.get("phases_after") == ["a2", "a1"]
    assert comparison["sides"]["after"]["phases"] == 2


def test_first_leaves_out_phases_after_when_it_is_absent(tmp_path: Path, clock: Clock) -> None:
    project = _world_with_boundary(tmp_path, clock)
    _land_after(project, clock, {"a2": 12})
    comparison = compare_phases(tmp_path, "ph-boundary")
    assert "phases_after" not in comparison
    assert "phases_after" not in render_text(comparison)


def test_first_lists_the_later_subjects_in_text_output(tmp_path: Path, clock: Clock) -> None:
    project = _world_with_boundary(tmp_path, clock)
    _land_after(project, clock, {"a2": 13, "a1": 12})
    text = render_text(compare_phases(tmp_path, "ph-boundary", first=2))
    assert "phases_after\n  a1\n  a2\nunplaced\t0" in text


def test_cli_first_limits_the_later_side_in_text_and_json(
    tmp_path: Path, clock: Clock, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _world_with_boundary(tmp_path, clock)
    _land_after(project, clock, {"a2": 13, "a1": 12, "a3": 14})
    assert main(["metrics", "compare", "ph-boundary", str(tmp_path), "--first", "2"]) == 0
    assert "phases_after\n  a1\n  a2\n" in capsys.readouterr().out
    assert main(["metrics", "compare", "ph-boundary", str(tmp_path), "--first", "2", "--json"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["phases_after"] == ["a1", "a2"]
    assert printed["sides"]["after"]["phases"] == 2


@pytest.mark.parametrize("value", ["0", "-1", "x", "1.5"])
def test_cli_first_that_is_not_a_positive_integer_is_a_usage_error(
    tmp_path: Path, clock: Clock, capsys: pytest.CaptureFixture[str], value: str
) -> None:
    _world_with_boundary(tmp_path, clock)
    with pytest.raises(SystemExit) as stop:
        main(["metrics", "compare", "ph-boundary", str(tmp_path), "--first", value])
    assert stop.value.code == 2
    assert "--first" in capsys.readouterr().err
