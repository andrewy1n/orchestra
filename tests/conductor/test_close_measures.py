from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from canon_support import create
from conductor_support import CLOSE_PHASE as PHASE
from conductor_support import Landed, _git, make_landed

from orchestra.canon.sections import body_sections, body_subsections
from orchestra.canon.types import JsonObject
from orchestra.conductor.agents.telemetry import (
    RunFlags,
    RunState,
    RunTime,
    StoredRunStatus,
    append_run_time,
    read_run_times,
    run_times_path,
    write_run_state,
)

SHAPE = "## Shape\n\n- Risk: the close records measures\n- Size: 1500\n- Files: `work.txt`"


def _measure_lines(landed: Landed) -> dict[str, str]:
    record = landed.project.resolve("score:phase", PHASE)
    outcome = body_sections(record.get("body") or "")["Outcome"]
    measures = body_subsections(outcome)["Measures"]
    values: dict[str, str] = {}
    for line in measures.splitlines():
        if line.startswith("- "):
            label, _, value = line[2:].partition(": ")
            values[label] = value
    return values


def _repair_pass(landed: Landed, number: int) -> None:
    payload: JsonObject = {
        "phase": PHASE,
        "effort": "alpha",
        "round": number,
        "base_revision": "a" * 40,
        "result_revision": "b" * 40,
        "failure_fingerprints": [f"check:{number}"],
        "addressed": [],
        "lanes": ["lane-1"],
        "commits": [],
        "outcome": "partial",
    }
    create(
        landed.project,
        "conductor:repair-pass",
        f"{PHASE}-r{number}",
        payload,
        f"## Summary\n\nround {number}\n",
    )


def _set_body(landed: Landed, body: str) -> None:
    record = landed.project.resolve("score:phase", PHASE)
    landed.project.update(record["id"], body=body)


def test_close_records_all_measures_and_keeps_the_rest_of_the_body(tmp_path: Path) -> None:
    landed = make_landed(tmp_path)
    record = landed.project.resolve("score:phase", PHASE)
    original = record.get("body") or ""
    outcome = body_sections(original)["Outcome"]
    landing = "## Landing\n\nbranch: phase/p1\nbase: main\nrepo: .\n"
    prefix = (
        "## Problem\n\np\n\n## Approach\n\na\n\n## Exit criteria\n\ne\n\n"
        f"{SHAPE}\n\n## Outcome\n\n{outcome}\n\n"
    )
    _set_body(landed, prefix + landing)
    _repair_pass(landed, 1)
    _repair_pass(landed, 2)
    append_run_time(
        landed.repo,
        PHASE,
        RunTime(started_at="2026-12-13T07:00:00Z", ended_at="2026-12-13T07:01:00Z"),
    )
    append_run_time(
        landed.repo,
        PHASE,
        RunTime(started_at="2026-12-13T07:02:00Z", ended_at="2026-12-13T07:03:30Z"),
    )

    result = landed.close(landed.states("MERGED"))

    assert result.ready, result
    updated = landed.project.resolve("score:phase", PHASE)
    assert updated["lifecycle_state"] == "done"
    body = updated.get("body") or ""
    assert body.startswith(prefix)
    assert body.endswith(landing)
    assert body.count("### Measures") == 1
    assert _measure_lines(landed) == {
        "Estimated lines": "1500",
        "Changed lines": "1",
        "Delivery time": "150s",
        "Repair rounds": "2",
    }


def test_a_second_close_adds_nothing(tmp_path: Path) -> None:
    landed = make_landed(tmp_path)
    first = landed.close(landed.states("MERGED"))
    assert first.ready
    record = landed.project.resolve("score:phase", PHASE)
    body = record.get("body") or ""
    revision = record["revision"]

    second = landed.close(landed.states("MERGED"))

    assert second.actions == ()
    after = landed.project.resolve("score:phase", PHASE)
    assert after["revision"] == revision
    assert after.get("body") == body
    assert body.count("### Measures") == 1


def test_missing_sources_are_written_as_not_measured_and_named_in_actions(
    tmp_path: Path,
) -> None:
    landed = make_landed(tmp_path)

    result = landed.close(landed.states("MERGED"))

    assert result.ready
    values = _measure_lines(landed)
    assert values["Estimated lines"].startswith("not measured:")
    assert "## Shape" in values["Estimated lines"]
    assert values["Delivery time"].startswith("not measured:")
    assert "run time log" in values["Delivery time"]
    assert values["Changed lines"] == "1"
    assert values["Repair rounds"] == "0"
    actions = "\n".join(result.actions)
    assert "Estimated lines" in actions and "## Shape" in actions
    assert "Delivery time" in actions and "run time log" in actions


def test_a_merged_head_outside_the_clone_is_not_measured(tmp_path: Path) -> None:
    landed = make_landed(tmp_path)
    _git(landed.repo, "worktree", "remove", "--force", str(landed.phase_tree))
    _git(landed.repo, "worktree", "remove", "--force", str(landed.task_tree))
    _git(landed.repo, "branch", "-D", f"phase/{PHASE}")
    _git(landed.repo, "branch", "-D", f"task/{PHASE}/a")
    _set_body(
        landed,
        (landed.project.resolve("score:phase", PHASE).get("body") or "") + f"\n\n{SHAPE}\n",
    )

    result = landed.close(landed.states("MERGED", head="f" * 40))

    assert result.ready
    values = _measure_lines(landed)
    assert values["Changed lines"].startswith("not measured:")
    assert "not in the clone" in values["Changed lines"]
    assert any(
        "Changed lines" in action and "not in the clone" in action for action in result.actions
    )


def test_a_base_that_already_contains_the_head_is_not_measured(tmp_path: Path) -> None:
    landed = make_landed(tmp_path)
    _git(landed.repo, "update-ref", "refs/heads/main", landed.head)
    _set_body(
        landed,
        (landed.project.resolve("score:phase", PHASE).get("body") or "") + f"\n\n{SHAPE}\n",
    )

    result = landed.close(landed.states("MERGED"))

    assert result.ready
    values = _measure_lines(landed)
    assert values["Changed lines"].startswith("not measured:")
    assert "already contains" in values["Changed lines"]


def test_an_unparsable_run_time_log_is_not_measured(tmp_path: Path) -> None:
    landed = make_landed(tmp_path)
    _set_body(
        landed,
        (landed.project.resolve("score:phase", PHASE).get("body") or "") + f"\n\n{SHAPE}\n",
    )
    path = run_times_path(landed.repo, PHASE)
    path.parent.mkdir(parents=True)
    path.write_text("{broken\n", encoding="utf-8")

    result = landed.close(landed.states("MERGED"))

    assert result.ready
    values = _measure_lines(landed)
    assert values["Delivery time"].startswith("not measured:")
    assert str(path) in values["Delivery time"]
    assert any("Delivery time" in action and str(path) in action for action in result.actions)


def test_an_open_run_adds_its_time_until_close(tmp_path: Path) -> None:
    landed = make_landed(tmp_path)
    _set_body(
        landed,
        (landed.project.resolve("score:phase", PHASE).get("body") or "") + f"\n\n{SHAPE}\n",
    )
    append_run_time(
        landed.repo,
        PHASE,
        RunTime(started_at="2026-12-13T07:00:00Z", ended_at="2026-12-13T07:00:10Z"),
    )
    started = datetime.now(UTC) - timedelta(seconds=100)
    stamp = started.strftime("%Y-%m-%dT%H:%M:%SZ")
    write_run_state(
        landed.repo,
        RunState(
            pid=os.getpid(),
            phase=PHASE,
            status="running",
            stage="build",
            started_at=stamp,
            updated_at=stamp,
            flags=RunFlags(),
        ),
    )

    result = landed.close(landed.states("MERGED"))

    assert result.ready
    value = _measure_lines(landed)["Delivery time"]
    assert value.endswith("s")
    assert int(value[:-1]) >= 109
    assert int(value[:-1]) < 300


@pytest.mark.parametrize("status", ["done", "blocked", "failed"])
def test_close_records_a_terminal_run_missing_from_the_run_time_log(
    tmp_path: Path, status: StoredRunStatus
) -> None:
    landed = make_landed(tmp_path)
    started = "2026-12-13T07:00:00Z"
    ended = "2026-12-13T07:05:00Z"
    run_id = f"run-{status}"
    write_run_state(
        landed.repo,
        RunState(
            pid=os.getpid(),
            phase=PHASE,
            status=status,
            stage="finish",
            started_at=started,
            updated_at=ended,
            flags=RunFlags(),
            run_id=run_id,
        ),
    )

    result = landed.close(landed.states("MERGED"))

    assert result.ready
    assert _measure_lines(landed)["Delivery time"] == "300s"
    assert read_run_times(landed.repo, PHASE) == [
        RunTime(started_at=started, ended_at=ended, run_id=run_id)
    ]


def test_changed_lines_skip_binary_files(tmp_path: Path) -> None:
    landed = make_landed(tmp_path)
    _set_body(
        landed,
        (landed.project.resolve("score:phase", PHASE).get("body") or "") + f"\n\n{SHAPE}\n",
    )
    tree = landed.phase_tree
    (tree / "image.bin").write_bytes(b"\x00\x01\x02")
    _git(tree, "add", "image.bin")
    _git(tree, "commit", "-qm", "Add a binary file")
    landed.head = _git(tree, "rev-parse", "HEAD")

    result = landed.close(landed.states("MERGED"))

    assert result.ready
    assert _measure_lines(landed)["Changed lines"] == "1"
