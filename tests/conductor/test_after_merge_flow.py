from __future__ import annotations

import json

import pytest
from canon_support import create

from orchestra import cli
from orchestra.canon.project import open_store
from orchestra.canon.types import JsonObject, Record
from orchestra.tools import Git
from orchestra.tuner.evidence.levels import build_check_run_payload
from tests.conductor.test_after_merge_findings import (
    CONFIG,
    PHASE_AREA_LEVEL,
    World,
    _git,
    areas,
    world,
)
from tests.conductor.test_escapes import EXTRA

__all__ = ["areas", "world"]

IDEA_TYPE = "composer:idea"
ESCAPE_TYPE = "tuner:escape"


def _records(world: World, prefix: str, *, record_type: str = IDEA_TYPE) -> list[Record]:
    return [
        idea
        for idea in world.records(record_type)
        if str(idea["payload"].get("source", "")).startswith(prefix)
    ]


def _history(world: World, check: str, count: int, duration: float) -> None:
    project = open_store(world.store)
    for number in range(count):
        payload = build_check_run_payload(
            subject="nightly",
            check=check,
            kind="static",
            trigger="commit",
            levels=("nightly",),
            revision=f"{number:040x}",
            result="pass",
            effort="",
            phase="nightly",
            duration_s=duration,
        )
        create(project, "tuner:check-run", "nightly", payload)


def _earlier_passes(world: World) -> None:
    project = open_store(world.store)
    for trigger, level in (("task-close", "closing"), ("phase-verify", "verifying")):
        payload = build_check_run_payload(
            subject="p1",
            check="good",
            kind="static",
            trigger=trigger,
            levels=(level,),
            revision="a" * 40,
            result="pass",
            effort="alpha",
            phase="p1",
        )
        create(project, "tuner:check-run", "p1", payload)


def _configure(world: World) -> None:
    (world.repo / "orchestra.toml").write_text(CONFIG + EXTRA, encoding="utf-8")
    _git(world.repo, "commit", "-qam", "configure")


@pytest.mark.usefixtures("areas")
def test_failing_post_merge_level_writes_one_finding_and_one_updated_repair(
    world: World,
) -> None:
    head = world.landed_head()
    world.produce(PHASE_AREA_LEVEL)
    world.ingested()
    world.assert_on_phase("p1", "alpha")
    (idea,) = _records(world, "check:smoke", record_type="score:repair")
    assert idea["payload"]["effort"] == "alpha"
    assert head in (idea.get("body") or "")
    (world.repo / "next.txt").write_text("next\n", encoding="utf-8")
    _git(world.repo, "add", "next.txt")
    _git(world.repo, "commit", "-qm", "next")
    world.produce(PHASE_AREA_LEVEL)
    world.ingested()
    (again,) = _records(world, "check:smoke", record_type="score:repair")
    assert again["id"] == idea["id"]
    assert (again.get("body") or "").startswith(idea.get("body") or "")
    assert again["revision"] != idea["revision"]
    assert open_store(world.store).validate() == []


@pytest.mark.usefixtures("areas")
def test_failure_after_earlier_passes_writes_one_escape_even_when_ingested_twice(
    world: World,
) -> None:
    _configure(world)
    _earlier_passes(world)
    head = world.landed_head()
    world.produce(PHASE_AREA_LEVEL)
    world.ingested()
    world.ingested()
    (escape,) = world.records(ESCAPE_TYPE)
    payload = escape["payload"]
    assert (payload["check"], payload["level"], payload["revision"]) == (
        "smoke",
        PHASE_AREA_LEVEL,
        head,
    )
    assert payload["revision"] == Git(world.repo).head()
    assert payload["earlier_levels"] == ["closing", "verifying"]
    assert payload["phase"] == "p1"
    assert open_store(world.store).validate() == []


def _stdout(world: World, *argv: str) -> JsonObject:
    code = cli.main([*argv, "--cwd", str(world.repo), "--store", str(world.store)])
    assert code == 0
    out: JsonObject = json.loads(world.capsys.readouterr().out)
    return out


@pytest.mark.usefixtures("areas")
def test_stats_and_tune_read_history_and_leave_the_catalog_bytes_unchanged(world: World) -> None:
    _history(world, "good", 50, 400.0)
    catalog = world.repo / "orchestra.toml"
    before = catalog.read_bytes()
    stats = _stdout(world, "levels", "stats")
    checks = stats["checks"]
    assert isinstance(checks, dict) and "good" in checks
    tuned = _stdout(world, "levels", "tune")
    proposals = tuned["proposals"]
    assert isinstance(proposals, list) and len(proposals) == 1
    assert catalog.read_bytes() == before
    (idea,) = _records(world, "tune:good")
    assert idea["payload"]["kind"] == "deliver"
    _stdout(world, "levels", "tune")
    assert catalog.read_bytes() == before
    assert len(_records(world, "tune:good")) == 1
