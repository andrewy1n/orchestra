from __future__ import annotations

import json
import shlex
from pathlib import Path

import pytest
from canon_support import create

from orchestra.canon.project import open_store
from orchestra.canon.types import JsonObject, Record
from orchestra.stage.repair_sources import record_review_follow_up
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

REPAIR_TYPE = "score:repair"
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


def _repairs(world: World, check: str = "smoke") -> list[Record]:
    return [
        repair
        for repair in world.records(REPAIR_TYPE)
        if repair["payload"].get("source") == f"check:{check}"
    ]


def _only_repair(world: World, check: str = "smoke") -> Record:
    found = _repairs(world, check)
    assert len(found) == 1, found
    return found[0]


def _open_repair(world: World, check: str = "smoke") -> Record:
    found = [repair for repair in _repairs(world, check) if "resolution" not in repair["payload"]]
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


def _assert_names(repair: Record, *words: str) -> None:
    body = repair.get("body") or ""
    for word in words:
        assert word in body, body


def _assert_valid(world: World) -> None:
    assert open_store(world.store).validate() == []


def _close(world: World, repair: Record, status: str) -> None:
    payload: JsonObject = {"resolution": status, "resolution_reason": "Test closure"}
    open_store(world.store).update(repair["id"], payload=payload)


def _snapshot(world: World) -> list[tuple[str, str]]:
    return sorted((repair["id"], repair["revision"]) for repair in world.records(REPAIR_TYPE))


@pytest.mark.usefixtures("areas")
def test_attributed_failure_opens_a_repair_on_the_effort(world: World) -> None:
    head = world.landed_head()
    _fail(world, PHASE_AREA_LEVEL)
    repair = _only_repair(world)
    assert world.records(REPAIR_TYPE) == [repair]
    assert repair["payload"]["effort"] == "alpha"
    assert repair["payload"]["cause"] == _finding_at(world, head)["id"]
    assert (
        open_store(world.store).get(str(repair["payload"]["repro"]))["payload"]["result"] == "fail"
    )
    assert not repair["payload"].get("area")
    _assert_names(repair, "smoke", PHASE_AREA_LEVEL, head, _finding_at(world, head)["id"])
    _assert_valid(world)


@pytest.mark.usefixtures("areas")
def test_unattributed_failure_opens_a_repair_on_the_area(world: World) -> None:
    _fail(world, SCHEDULE_LEVEL)
    repair = _only_repair(world)
    assert repair["payload"]["area"] == NIGHTLY_AREA
    assert not repair["payload"].get("effort")
    head = _head(world)
    _assert_names(repair, "smoke", SCHEDULE_LEVEL, head, _finding_at(world, head)["id"])
    _assert_valid(world)


@pytest.mark.usefixtures("areas")
def test_each_failing_check_opens_its_own_repair(world: World) -> None:
    _fail(world, "double")
    head = _head(world)
    for check in ("smoke", "audit"):
        _assert_names(_only_repair(world, check), check, _finding_at(world, head, check)["id"])
    assert len(world.records(REPAIR_TYPE)) == 2


@pytest.mark.usefixtures("areas")
def test_sarif_failure_opens_a_repair_naming_the_new_fingerprints(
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
    _assert_names(_only_repair(world, "lint"), *fingerprints)


def test_missing_area_for_one_failure_still_opens_repairs_for_written_findings(
    world: World,
) -> None:
    world.area(MERGED_AREA)
    _combined(world, "double", SCHEDULE_LEVEL)
    code, err = world.ingest()
    assert code != 0
    assert NIGHTLY_AREA in err
    assert len(world.findings()) == 2
    _only_repair(world, "smoke")
    _only_repair(world, "audit")


@pytest.mark.usefixtures("areas")
@pytest.mark.parametrize("check", ["smoke", LONG_CHECK], ids=["short-id", "long-id"])
@pytest.mark.parametrize("status", ["fixed", "wont-fix"])
def test_failure_after_a_closed_repair_opens_a_new_repair_with_a_distinct_subject(
    world: World, status: str, check: str
) -> None:
    if check != "smoke":
        _configure(world, CONFIG.replace("smoke", check))
    _fail(world, SCHEDULE_LEVEL)
    first = _only_repair(world, check)
    _close(world, first, status)
    closed = _only_repair(world, check)
    head = _advance(world, "next.txt")
    _fail(world, SCHEDULE_LEVEL)
    new = _open_repair(world, check)
    assert new["subject"] != first["subject"]
    assert new["payload"].get("recurrence_of") == (first["subject"] if status == "fixed" else None)
    assert len(_repairs(world, check)) == 2
    assert closed in _repairs(world, check)
    _assert_names(new, head, _finding_at(world, head, check)["id"])
    _assert_valid(world)


@pytest.mark.usefixtures("areas")
def test_repeat_failure_updates_the_existing_repair(world: World) -> None:
    first_head = _head(world)
    _fail(world, SCHEDULE_LEVEL)
    first = _only_repair(world)
    second_head = _advance(world, "next.txt")
    _fail(world, SCHEDULE_LEVEL)
    repair = _only_repair(world)
    assert repair["id"] == first["id"]
    assert repair["payload"] == first["payload"]
    assert (repair.get("body") or "").startswith(first.get("body") or "")
    _assert_names(
        repair,
        first_head,
        _finding_at(world, first_head)["id"],
        second_head,
        _finding_at(world, second_head)["id"],
    )
    _assert_valid(world)


@pytest.mark.usefixtures("areas")
def test_repeat_failure_from_another_level_in_one_bundle_keeps_one_repair(world: World) -> None:
    world.landed_head()
    _combined(world, PHASE_AREA_LEVEL, SCHEDULE_LEVEL)
    world.ingested()
    assert len(world.findings()) == 2
    repair = _only_repair(world)
    _assert_names(repair, PHASE_AREA_LEVEL, SCHEDULE_LEVEL, *(f["id"] for f in world.findings()))
    _assert_valid(world)


@pytest.mark.usefixtures("areas")
def test_repeat_ingest_of_the_same_check_run_changes_nothing(world: World) -> None:
    _fail(world, SCHEDULE_LEVEL)
    _only_repair(world)
    before = _snapshot(world)
    world.ingested()
    assert _snapshot(world) == before


@pytest.mark.usefixtures("areas")
def test_repeat_ingest_of_an_older_check_run_changes_nothing(world: World) -> None:
    _fail(world, SCHEDULE_LEVEL)
    older = world.bundle.read_text(encoding="utf-8")
    _advance(world, "next.txt")
    _fail(world, SCHEDULE_LEVEL)
    _only_repair(world)
    before = _snapshot(world)
    world.bundle.write_text(older, encoding="utf-8")
    world.ingested()
    assert _snapshot(world) == before


@pytest.mark.usefixtures("areas")
@pytest.mark.parametrize("status", ["fixed", "wont-fix"])
def test_repeat_ingest_of_a_check_run_on_a_closed_repair_changes_nothing(
    world: World, status: str
) -> None:
    _fail(world, SCHEDULE_LEVEL)
    _close(world, _only_repair(world), status)
    before = _snapshot(world)
    world.ingested()
    assert _snapshot(world) == before


@pytest.mark.usefixtures("areas")
def test_repeat_failure_after_a_dismissal_updates_only_the_new_repair(world: World) -> None:
    _fail(world, SCHEDULE_LEVEL)
    _close(world, _only_repair(world), "wont-fix")
    dismissed = _only_repair(world)
    _advance(world, "second.txt")
    _fail(world, SCHEDULE_LEVEL)
    new = _open_repair(world)
    third = _advance(world, "third.txt")
    _fail(world, SCHEDULE_LEVEL)
    updated = _open_repair(world)
    assert updated["id"] == new["id"]
    assert len(_repairs(world)) == 2
    assert dismissed in _repairs(world)
    _assert_names(updated, third)


@pytest.mark.usefixtures("areas")
def test_repeat_ingest_repairs_a_missing_repair_for_an_existing_finding(world: World) -> None:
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
    repair = _only_repair(world)
    assert repair["payload"]["area"] == NIGHTLY_AREA
    _assert_names(repair, "smoke", SCHEDULE_LEVEL, _head(world), finding["id"])
    before = _snapshot(world)
    world.ingested()
    assert _snapshot(world) == before


@pytest.mark.parametrize(
    ("kind", "record_type"),
    [
        ("behavior-bug", REPAIR_TYPE),
        ("invariant-violation", REPAIR_TYPE),
        ("data-loss", REPAIR_TYPE),
        ("visual-defect", REPAIR_TYPE),
        ("missing-test", "composer:idea"),
        ("spec-gap", "composer:idea"),
        ("repo-rule", "composer:idea"),
    ],
)
def test_late_findings_route_once(world: World, kind: str, record_type: str) -> None:
    project = open_store(world.store)
    subject = "review-follow-up-example"

    def follow_up() -> None:
        record_review_follow_up(
            project,
            subject,
            {
                "kind": kind,
                "observed": "Zero",
                "expected": "One",
                "task": "work",
                "severity": "major",
            },
            phase="p1",
            effort="alpha",
        )

    follow_up()
    token = project.change_token()
    follow_up()
    assert project.change_token() == token
    (record,) = project.list(record_type)
    assert record["subject"] == subject
    if record_type == REPAIR_TYPE:
        assert "repro" not in record["payload"]
        assert "## Observed" in record.get("body", "")
    else:
        assert "kind" not in record["payload"]
        assert "phase" not in record["payload"]
        assert record["payload"]["source"] == "review:p1"
        assert record.get("body", "").startswith("# Zero\n\n## Problem\n\nZero\n\n")
        assert "## Success\n\nOne\n" in record.get("body", "")
    assert project.validate() == []
