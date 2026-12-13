from __future__ import annotations

from typing import Literal

import pytest
from canon_support import create

from orchestra.canon.project import open_store
from orchestra.canon.types import Record
from orchestra.tools import Git
from orchestra.tuner.evidence.levels import build_check_run_payload
from tests.conductor.test_after_merge_findings import (
    CONFIG,
    PHASE_AREA_LEVEL,
    SCHEDULE_LEVEL,
    World,
    _git,
    areas,
    world,
)

__all__ = ["areas", "world"]

ESCAPE_TYPE = "tuner:escape"
Result = Literal["pass", "fail", "blocked", "insufficient", "skip"]

EXTRA = """
[checks.docs-check]
kind = "static"
command = "true"
scope = ["docs/"]

[checks.src-check]
kind = "static"
command = "true"
scope = ["src/"]

[checks.src-smoke]
kind = "static"
command = "false"
scope = ["src/app/"]

[checks.advice]
kind = "static"
command = "true"
gate = "advise"

[levels.closing]
trigger = "task-close"
budget = 60
checks = ["good", "docs-check", "src-check", "advice"]

[levels.verifying]
trigger = "phase-verify"
budget = 60
checks = ["good", "docs-check", "src-check", "advice"]

[levels.landing]
trigger = "land"
budget = 60
checks = ["good", "advice"]

[levels.scoped]
trigger = "post-merge"
area = "delivery"
budget = 60
checks = ["src-smoke"]
"""


def _configure(world: World) -> str:
    (world.repo / "orchestra.toml").write_text(CONFIG + EXTRA, encoding="utf-8")
    _git(world.repo, "commit", "-qam", "configure")
    return Git(world.repo).head() or ""


def _earlier(
    world: World, phase: str, check: str, level: str, trigger: str, result: Result = "pass"
) -> None:
    payload = build_check_run_payload(
        subject=phase,
        check=check,
        kind="static",
        trigger=trigger,
        levels=(level,),
        revision="a" * 40,
        result=result,
        effort="alpha",
        phase=phase,
        skip_reason="unchanged" if result == "skip" else None,
    )
    create(open_store(world.store), "tuner:check-run", phase, payload)


def _passed_everywhere(world: World) -> None:
    for check in ("good", "docs-check", "src-check"):
        _earlier(world, "p1", check, "closing", "task-close")
        _earlier(world, "p1", check, "verifying", "phase-verify")
    _earlier(world, "p1", "good", "landing", "land")


def _escapes(world: World) -> list[Record]:
    return world.records(ESCAPE_TYPE)


def _fail_merged(world: World, level: str = PHASE_AREA_LEVEL) -> str:
    head = world.landed_head()
    world.produce(level)
    world.ingested()
    return head


@pytest.mark.usefixtures("areas")
def test_failure_after_every_earlier_level_passed_writes_an_escape(world: World) -> None:
    _configure(world)
    _passed_everywhere(world)
    head = _fail_merged(world)
    (escape,) = _escapes(world)
    payload = escape["payload"]
    assert payload["check"] == "smoke"
    assert payload["level"] == PHASE_AREA_LEVEL
    assert payload["revision"] == head
    assert payload["earlier_levels"] == ["closing", "landing", "verifying"]
    assert payload["effort"] == "alpha"
    assert payload["phase"] == "p1"
    assert open_store(world.store).validate() == []


@pytest.mark.usefixtures("areas")
def test_failure_without_earlier_check_runs_writes_no_escape(world: World) -> None:
    _configure(world)
    _fail_merged(world)
    assert _escapes(world) == []


@pytest.mark.usefixtures("areas")
@pytest.mark.parametrize("result", ["fail", "blocked", "insufficient"])
def test_an_earlier_check_that_did_not_pass_writes_no_escape(world: World, result: Result) -> None:
    _configure(world)
    _passed_everywhere(world)
    _earlier(world, "p1", "docs-check", "verifying", "phase-verify", result)
    _fail_merged(world)
    assert _escapes(world) == []


@pytest.mark.usefixtures("areas")
def test_the_latest_result_of_an_earlier_check_decides(world: World) -> None:
    _configure(world)
    _passed_everywhere(world)
    _earlier(world, "p1", "good", "closing", "task-close", "fail")
    _earlier(world, "p1", "good", "closing", "task-close", "pass")
    _fail_merged(world)
    assert len(_escapes(world)) == 1


@pytest.mark.usefixtures("areas")
def test_a_later_failure_of_an_earlier_check_writes_no_escape(world: World) -> None:
    _configure(world)
    _passed_everywhere(world)
    _earlier(world, "p1", "good", "closing", "task-close", "fail")
    _fail_merged(world)
    assert _escapes(world) == []


@pytest.mark.usefixtures("areas")
def test_skip_is_neutral_but_needs_one_real_pass(world: World) -> None:
    _configure(world)
    _earlier(world, "p1", "good", "closing", "task-close", "skip")
    _fail_merged(world)
    assert _escapes(world) == []
    _earlier(world, "p1", "docs-check", "closing", "task-close", "pass")
    world.ingested()
    assert len(_escapes(world)) == 1


@pytest.mark.usefixtures("areas")
def test_an_advisory_earlier_failure_is_ignored(world: World) -> None:
    _configure(world)
    _passed_everywhere(world)
    _earlier(world, "p1", "advice", "verifying", "phase-verify", "fail")
    _fail_merged(world)
    assert len(_escapes(world)) == 1


@pytest.mark.usefixtures("areas")
def test_only_checks_whose_scope_overlaps_the_failing_check_count(world: World) -> None:
    _configure(world)
    _earlier(world, "p1", "src-check", "closing", "task-close", "pass")
    _earlier(world, "p1", "docs-check", "closing", "task-close", "fail")
    _fail_merged(world, "scoped")
    (escape,) = _escapes(world)
    assert escape["payload"]["earlier_levels"] == ["closing"]


@pytest.mark.usefixtures("areas")
def test_a_failed_earlier_check_on_an_overlapping_scope_writes_no_escape(world: World) -> None:
    _configure(world)
    _earlier(world, "p1", "src-check", "closing", "task-close", "fail")
    _earlier(world, "p1", "good", "closing", "task-close", "pass")
    _fail_merged(world, "scoped")
    assert _escapes(world) == []


@pytest.mark.usefixtures("areas")
def test_a_repeat_ingest_writes_no_second_escape(world: World) -> None:
    _configure(world)
    _passed_everywhere(world)
    _fail_merged(world)
    world.ingested()
    assert len(_escapes(world)) == 1


@pytest.mark.usefixtures("areas")
def test_an_unattributed_failure_writes_no_escape(world: World) -> None:
    _configure(world)
    _passed_everywhere(world)
    world.produce(PHASE_AREA_LEVEL)
    world.ingested()
    assert _escapes(world) == []


@pytest.mark.usefixtures("areas")
def test_a_schedule_failure_writes_no_escape(world: World) -> None:
    _configure(world)
    _passed_everywhere(world)
    world.landed_head()
    world.produce(SCHEDULE_LEVEL)
    world.ingested()
    assert _escapes(world) == []
