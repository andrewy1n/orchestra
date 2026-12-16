from __future__ import annotations

import json
import shlex
from pathlib import Path

import pytest
from canon_support import create

from orchestra.canon.project import open_store
from orchestra.canon.types import JsonObject, Record
from orchestra.tools import Git
from orchestra.tuner.evidence.bundle import write_bundle
from orchestra.tuner.evidence.evidence_facts import CHECK_RUN_TYPE, FINDING_TYPE
from orchestra.tuner.evidence.ingest import ingest_bundles
from orchestra.tuner.evidence.sarif import parse_sarif
from tests.conductor.test_after_merge_findings import (
    CONFIG,
    MERGED_AREA,
    NIGHTLY_AREA,
    PHASE_AREA_LEVEL,
    SCHEDULE_LEVEL,
    World,
    areas,
    world,
)

__all__ = ["areas", "world"]

IDEA_TYPE = "composer:idea"
LONG_CHECK = "smoke-" + "x" * 70


@pytest.fixture(autouse=True)
def _unpinned_store(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("CANON_STORE", "ORCHESTRA_STORE"):
        monkeypatch.delenv(name, raising=False)


def _git(world: World, *args: str) -> str:
    return Git(world.repo).text("-c", "user.name=t", "-c", "user.email=t@t", *args)


def _head(world: World) -> str:
    return _git(world, "rev-parse", "HEAD")


def _advance(world: World, name: str) -> str:
    (world.repo / name).write_text(f"{name}\n", encoding="utf-8")
    _git(world, "add", name)
    _git(world, "commit", "-qm", name)
    return _head(world)


def _configure(world: World, config: str) -> None:
    (world.repo / "orchestra.toml").write_text(config, encoding="utf-8")
    _git(world, "commit", "-qam", "configure")


def _fail(world: World, level: str) -> None:
    world.produce(level)
    world.ingested()


def _combined(world: World, *levels: str) -> None:
    results: list[JsonObject] = []
    for level in levels:
        results.extend(world.produce(level))
    write_bundle(world.bundle, results)


def _ideas(world: World, check: str = "smoke") -> list[Record]:
    return [
        idea
        for idea in world.records(IDEA_TYPE)
        if idea["payload"].get("source") == f"check:{check}"
    ]


def _only_idea(world: World, check: str = "smoke") -> Record:
    found = _ideas(world, check)
    assert len(found) == 1, found
    return found[0]


def _open_idea(world: World, check: str = "smoke") -> Record:
    found = [idea for idea in _ideas(world, check) if idea["payload"]["status"] == "open"]
    assert len(found) == 1, found
    return found[0]


def _finding_at(world: World, revision: str, check: str = "smoke") -> Record:
    runs = {
        f"{CHECK_RUN_TYPE} {run['id']}"
        for run in world.records(CHECK_RUN_TYPE)
        if run["payload"]["revision"] == revision and run["payload"]["check"] == check
    }
    found = [finding for finding in world.findings() if finding["payload"]["basis"] in runs]
    assert len(found) == 1, found
    return found[0]


def _assert_names(idea: Record, *words: str) -> None:
    body = idea.get("body") or ""
    for word in words:
        assert word in body, body


def _assert_valid(world: World) -> None:
    assert open_store(world.store).validate() == []


def _close(world: World, idea: Record, status: str) -> None:
    payload: JsonObject = {"status": status}
    if status == "dismissed":
        payload["dismissed_reason"] = "wont-do"
    open_store(world.store).update(idea["id"], payload=payload)


def _snapshot(world: World) -> list[tuple[str, str]]:
    return sorted((idea["id"], idea["revision"]) for idea in world.records(IDEA_TYPE))


@pytest.mark.usefixtures("areas")
def test_attributed_failure_opens_a_repair_idea_on_the_effort(world: World) -> None:
    head = world.landed_head()
    _fail(world, PHASE_AREA_LEVEL)
    idea = _only_idea(world)
    assert world.records(IDEA_TYPE) == [idea]
    assert idea["payload"]["status"] == "open"
    assert idea["payload"]["kind"] == "repair"
    assert idea["payload"]["effort"] == "alpha"
    assert not idea["payload"].get("area")
    _assert_names(idea, "smoke", PHASE_AREA_LEVEL, head, _finding_at(world, head)["id"])
    _assert_valid(world)


@pytest.mark.usefixtures("areas")
def test_unattributed_failure_opens_a_repair_idea_on_the_area(world: World) -> None:
    _fail(world, SCHEDULE_LEVEL)
    idea = _only_idea(world)
    assert idea["payload"]["kind"] == "repair"
    assert idea["payload"]["area"] == NIGHTLY_AREA
    assert not idea["payload"].get("effort")
    head = _head(world)
    _assert_names(idea, "smoke", SCHEDULE_LEVEL, head, _finding_at(world, head)["id"])
    _assert_valid(world)


@pytest.mark.usefixtures("areas")
def test_each_failing_check_opens_its_own_repair_idea(world: World) -> None:
    _fail(world, "double")
    head = _head(world)
    for check in ("smoke", "audit"):
        _assert_names(_only_idea(world, check), check, _finding_at(world, head, check)["id"])
    assert len(world.records(IDEA_TYPE)) == 2


@pytest.mark.usefixtures("areas")
def test_sarif_failure_opens_a_repair_idea_naming_the_new_fingerprints(
    world: World, tmp_path: Path
) -> None:
    results = [
        {
            "ruleId": "no-print",
            "locations": [
                {
                    "physicalLocation": {
                        "artifactLocation": {"uri": "a.py"},
                        "region": {"startLine": line, "snippet": {"text": f"print({line})"}},
                    }
                }
            ],
        }
        for line in (1, 2)
    ]
    report = json.dumps({"version": "2.1.0", "runs": [{"results": results}]})
    source = tmp_path / "report.sarif"
    source.write_text(report, encoding="utf-8")
    command = f"cp {shlex.quote(str(source))} {{sarif}}"
    (world.repo / ".gitignore").write_text(".suite/\n", encoding="utf-8")
    _git(world, "add", ".gitignore")
    _configure(
        world,
        f'{CONFIG}\n[checks.lint]\nkind = "static"\ncommand = """{command}"""\n'
        "sarif = true\nok_exit_codes = [0]\n\n"
        f'[levels.linted]\ntrigger = "schedule"\narea = "{NIGHTLY_AREA}"\n'
        'budget = 60\nchecks = ["lint"]\n',
    )
    _fail(world, "linted")
    fingerprints = [finding.fingerprint for finding in parse_sarif(report)]
    assert len(fingerprints) == 2
    _assert_names(_only_idea(world, "lint"), *fingerprints)


def test_missing_area_for_one_failure_still_opens_ideas_for_written_findings(
    world: World,
) -> None:
    world.area(MERGED_AREA)
    _combined(world, "double", SCHEDULE_LEVEL)
    code, err = world.ingest()
    assert code != 0
    assert NIGHTLY_AREA in err
    assert len(world.findings()) == 2
    _only_idea(world, "smoke")
    _only_idea(world, "audit")


@pytest.mark.usefixtures("areas")
@pytest.mark.parametrize("check", ["smoke", LONG_CHECK], ids=["short-id", "long-id"])
@pytest.mark.parametrize("status", ["promoted", "dismissed"])
def test_failure_after_a_closed_idea_opens_a_new_idea_with_a_distinct_subject(
    world: World, status: str, check: str
) -> None:
    if check != "smoke":
        _configure(world, CONFIG.replace("smoke", check))
    _fail(world, SCHEDULE_LEVEL)
    first = _only_idea(world, check)
    _close(world, first, status)
    closed = _only_idea(world, check)
    head = _advance(world, "next.txt")
    _fail(world, SCHEDULE_LEVEL)
    new = _open_idea(world, check)
    assert new["subject"] != first["subject"]
    assert len(_ideas(world, check)) == 2
    assert closed in _ideas(world, check)
    _assert_names(new, head, _finding_at(world, head, check)["id"])
    _assert_valid(world)


@pytest.mark.usefixtures("areas")
def test_repeat_failure_updates_the_existing_repair_idea(world: World) -> None:
    first_head = _head(world)
    _fail(world, SCHEDULE_LEVEL)
    first = _only_idea(world)
    second_head = _advance(world, "next.txt")
    _fail(world, SCHEDULE_LEVEL)
    idea = _only_idea(world)
    assert idea["id"] == first["id"]
    assert idea["payload"] == first["payload"]
    assert (idea.get("body") or "").startswith(first.get("body") or "")
    _assert_names(
        idea,
        first_head,
        _finding_at(world, first_head)["id"],
        second_head,
        _finding_at(world, second_head)["id"],
    )
    _assert_valid(world)


@pytest.mark.usefixtures("areas")
def test_repeat_failure_from_another_level_in_one_bundle_keeps_one_idea(world: World) -> None:
    world.landed_head()
    _combined(world, PHASE_AREA_LEVEL, SCHEDULE_LEVEL)
    world.ingested()
    assert len(world.findings()) == 2
    idea = _only_idea(world)
    _assert_names(idea, PHASE_AREA_LEVEL, SCHEDULE_LEVEL, *(f["id"] for f in world.findings()))
    _assert_valid(world)


@pytest.mark.usefixtures("areas")
def test_repeat_ingest_of_the_same_check_run_changes_nothing(world: World) -> None:
    _fail(world, SCHEDULE_LEVEL)
    _only_idea(world)
    before = _snapshot(world)
    world.ingested()
    assert _snapshot(world) == before


@pytest.mark.usefixtures("areas")
def test_repeat_ingest_of_an_older_check_run_changes_nothing(world: World) -> None:
    _fail(world, SCHEDULE_LEVEL)
    older = world.bundle.read_text(encoding="utf-8")
    _advance(world, "next.txt")
    _fail(world, SCHEDULE_LEVEL)
    _only_idea(world)
    before = _snapshot(world)
    world.bundle.write_text(older, encoding="utf-8")
    world.ingested()
    assert _snapshot(world) == before


@pytest.mark.usefixtures("areas")
@pytest.mark.parametrize("status", ["promoted", "dismissed"])
def test_repeat_ingest_of_a_check_run_on_a_closed_idea_changes_nothing(
    world: World, status: str
) -> None:
    _fail(world, SCHEDULE_LEVEL)
    _close(world, _only_idea(world), status)
    before = _snapshot(world)
    world.ingested()
    assert _snapshot(world) == before


@pytest.mark.usefixtures("areas")
def test_repeat_failure_after_a_dismissal_updates_only_the_new_idea(world: World) -> None:
    _fail(world, SCHEDULE_LEVEL)
    _close(world, _only_idea(world), "dismissed")
    dismissed = _only_idea(world)
    _advance(world, "second.txt")
    _fail(world, SCHEDULE_LEVEL)
    new = _open_idea(world)
    third = _advance(world, "third.txt")
    _fail(world, SCHEDULE_LEVEL)
    updated = _open_idea(world)
    assert updated["id"] == new["id"]
    assert len(_ideas(world)) == 2
    assert dismissed in _ideas(world)
    _assert_names(updated, third)


@pytest.mark.usefixtures("areas")
def test_repeat_ingest_repairs_a_missing_idea_for_an_existing_finding(world: World) -> None:
    world.produce(SCHEDULE_LEVEL)
    project = open_store(world.store)
    written = ingest_bundles(project, world.repo, [world.bundle])
    run = next(record for record in written if record["payload"]["check"] == "smoke")
    finding = create(
        project,
        FINDING_TYPE,
        NIGHTLY_AREA,
        {
            "claim": "Nightly smoke failed",
            "basis": f"{CHECK_RUN_TYPE} {run['id']}",
            "invalidated_when": "i",
            "needs": "human",
            "effort": "",
            "area": NIGHTLY_AREA,
        },
    )
    world.ingested()
    assert world.only_finding()["id"] == finding["id"]
    idea = _only_idea(world)
    assert idea["payload"]["area"] == NIGHTLY_AREA
    _assert_names(idea, "smoke", SCHEDULE_LEVEL, _head(world), finding["id"])
    before = _snapshot(world)
    world.ingested()
    assert _snapshot(world) == before
