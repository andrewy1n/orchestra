from __future__ import annotations

import argparse
import cProfile
import gzip
import json
import shutil
import sqlite3
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from types import CodeType
from typing import Literal, ParamSpec

import pytest

from orchestra.canon import cli as canon_cli
from orchestra.canon.check_run import read_check_run
from orchestra.canon.errors import RecordShapeError, StoreError
from orchestra.canon.project import Project, open_store
from orchestra.canon.query import REFERENCE_FIELDS, RecordQuery
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.conductor.verification.evidence.head_evidence import (
    EvidenceIndex,
    acceptance_latest,
    acceptance_runs,
)
from orchestra.conductor.verification.requirements import requirement_status
from orchestra.score.lookups import PreparedRecordsError, prepare_records, records_of_type
from orchestra.score.planning.work_item import read_work_item
from orchestra.views import cli as view_cli
from orchestra.views import render as views
from orchestra.views import status as status_cli
from orchestra.views.read import snapshot, stages, store
from orchestra.views.read.status_scope import status_count, status_lines
from scripts.benchmark_cli import Fixture, build_fixture


class CountedRecords(list[Record]):
    def __init__(self, records: list[Record]) -> None:
        super().__init__(records)
        self.visits = 0

    def __iter__(self) -> Iterator[Record]:
        for record in super().__iter__():
            self.visits += 1
            yield record


@pytest.fixture(scope="session")
def real_shape(tmp_path_factory: pytest.TempPathFactory) -> Fixture:
    return build_fixture(tmp_path_factory.mktemp("real-shape") / "store", real_shape=True)


def test_real_shape_distribution(real_shape: Fixture) -> None:
    records = _project(real_shape, read_only=True).records()
    assert Counter(r["record_type"] for r in records) == {
        "score:effort": 18,
        "score:phase": 270,
        "score:blueprint": 270,
        "score:work-item": 1691,
        "score:acceptance": 3382,
        "conductor:assignment": 5034,
        "conductor:execution-report": 5028,
        "conductor:landing": 250,
        "tuner:check-run": 18365,
    }
    assert (
        sum(r["record_type"] == "score:phase" and r["lifecycle_state"] == "done" for r in records)
        == 250
    )


P = ParamSpec("P")


class ReadCounts:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.statements = 0
        self.record_selects = 0
        self.token_rows = 0
        self.records: list[CountedRecords] = []
        connect = sqlite3.connect

        def traced_connect(
            database: str | Path,
            *,
            uri: bool = False,
            timeout: float = 5,
            isolation_level: Literal["DEFERRED", "IMMEDIATE", "EXCLUSIVE"] | None = "DEFERRED",
        ) -> sqlite3.Connection:
            connection = connect(
                database, uri=uri, timeout=timeout, isolation_level=isolation_level
            )
            connection.set_trace_callback(self.trace)
            connection.row_factory = self.count_token_row
            return connection

        def count_result(
            read: Callable[P, list[Record]],
        ) -> Callable[P, list[Record]]:
            def counted(*args: P.args, **kwargs: P.kwargs) -> list[Record]:
                return self.count(read(*args, **kwargs))

            return counted

        monkeypatch.setattr(sqlite3, "connect", traced_connect)
        monkeypatch.setattr(Project, "records", count_result(Project.records))
        monkeypatch.setattr(Project, "list", count_result(Project.list))
        monkeypatch.setattr(Project, "select_records", count_result(Project.select_records))
        monkeypatch.setattr(views, "load_records", count_result(views.load_records))
        monkeypatch.setattr(store, "_catalog_cache", {})
        monkeypatch.setattr(store, "readable_acceptances", count_result(store.readable_acceptances))
        monkeypatch.setattr(stages, "_cache", {})

    def count(self, records: list[Record]) -> CountedRecords:
        counted = CountedRecords(records)
        self.records.append(counted)
        return counted

    def trace(self, statement: str) -> None:
        self.statements += 1
        if statement.startswith("SELECT records.record_json"):
            self.record_selects += 1

    def count_token_row(
        self, cursor: sqlite3.Cursor, row: tuple[object, ...]
    ) -> tuple[object, ...]:
        columns = cursor.description
        if (
            columns
            and len(columns) == 2
            and columns[0][0] == "record_id"
            and columns[1][0] == "revision"
        ):
            self.token_rows += 1
        return row

    @property
    def visits(self) -> int:
        return self.token_rows + sum(records.visits for records in self.records)


GOLDENS = Path(__file__).with_name("real_shape_goldens")
SNAPSHOT_TIME = datetime.fromisoformat("2026-01-03T00:00:00+00:00")
# Full-list visits include token rows. SQL limits include connection setup and
# the reference-schema check added by the SQLite migration. Status visits are
# two passes over the scoped efforts, phases, work items, and milestones
# (2 * 1979). A full-catalog read exceeds that. Statement counts include one
# connection per scoped query.
READ_LIMITS = {
    "status": (3_958, 212),
    "status-count": (3_958, 220),
    "handoff": (20 * 34_308, 64),
    "view-plan": (18 * 34_308, 64),
    "view-status": (16 * 34_308, 64),
    "view-verification": (18 * 34_308, 64),
    "dashboard-snapshot": (20 * 34_308, 36),
    "list-phases": (171_540, 43),
    "get-record": (0, 58),
    "change-token": (0, 20),
}


def _read_case(name: str, fixture: Fixture) -> str | None:
    if name == "dashboard-snapshot":
        result = asdict(
            snapshot.load_snapshot(_project(fixture, read_only=True), now=SNAPSHOT_TIME)
        )
        del result["token"]  # The store token is opaque and changes format across implementations.
        return json.dumps(result, sort_keys=True, default=str, separators=(",", ":")) + "\n"
    if name == "change-token":
        assert _project(fixture, read_only=True).change_token()
        return None
    if name in {"list-phases", "get-record"}:
        argv = (
            ["list", "--type", "score:phase", "--state", "done"]
            if name == "list-phases"
            else ["get", "--id", fixture.record_id]
        )
        args = canon_cli.build_parser().parse_args(argv, namespace=canon_cli.CanonArgs())
        args.root = fixture.root
        args.store = str(fixture.root / ".canon")
        assert args.func is not None
        assert args.func(args) == 0
        return None
    if name in {"status", "status-count"}:
        command = status_cli.commands()[0]
        argv = ["--count"] if name == "status-count" else []
    elif name == "handoff":
        command = next(command for command in view_cli.commands() if command.name == "handoff")
        argv = []
    else:
        command = next(command for command in view_cli.commands() if command.name == "view")
        argv = [name.removeprefix("view-")]
    parser = argparse.ArgumentParser()
    assert command.configure is not None and command.handle is not None
    command.configure(parser)
    assert command.handle(parser.parse_args(argv)) == 0
    return None


@pytest.mark.parametrize("name", READ_LIMITS)
def test_real_shape_read_paths(
    name: str,
    real_shape: Fixture,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(real_shape.root)
    for name_to_clear in ("ORCHESTRA_STORE", "CANON_STORE"):
        monkeypatch.delenv(name_to_clear, raising=False)
    monkeypatch.setenv("ORCHESTRA_NOW", SNAPSHOT_TIME.isoformat())
    counts = ReadCounts(monkeypatch)
    if name in {"status", "handoff"}:
        profiler = cProfile.Profile()
        serialized = profiler.runcall(_read_case, name, real_shape)
        parses = {
            entry.code.co_name: entry.callcount
            for entry in profiler.getstats()
            if isinstance(entry.code, CodeType)
            and entry.code.co_name in {"read_work_item", "read_acceptance", "_read_check_run"}
        }
        if name == "status":
            assert parses == {"read_work_item": 3_382}
        else:
            assert parses == {
                "read_work_item": 1691,
                "read_acceptance": 3382,
                "_read_check_run": 18365,
            }
    else:
        serialized = _read_case(name, real_shape)
    output = capsys.readouterr()
    assert not output.err
    if name not in {"list-phases", "get-record", "change-token"}:
        golden = GOLDENS / f"{name}.txt.gz"
        assert (serialized if serialized is not None else output.out) == gzip.decompress(
            golden.read_bytes()
        ).decode()
    else:
        match name:
            case "list-phases":
                assert json.loads(output.out)["count"] == 250
            case "get-record":
                assert json.loads(output.out)["id"] == real_shape.record_id
    visits, statements = READ_LIMITS[name]
    assert counts.visits <= visits, f"{name} visits {counts.visits} > {visits}"
    assert 0 < counts.statements <= statements, (
        f"{name} statements {counts.statements} > {statements}"
    )


def test_status_matches_snapshot_counts(fixture: Fixture) -> None:
    project = _project(fixture)
    project.create(
        record_type="conductor:landing",
        subject="benchmark-phase-000",
        payload={
            "phase": "benchmark-phase-000",
            "effort": "benchmark-effort",
            "number": 7,
            "url": "https://example.invalid/pull/7",
            "head_sha": "abc",
            "result": "blocked",
        },
    )
    project.create(
        record_type="composer:idea",
        subject="loose-idea",
        payload={"status": "open", "kind": "deliver"},
    )
    project.create(
        record_type="score:effort",
        subject="closed-effort",
        payload={"goal": "Closed", "kind": "deliver", "status": "closed"},
    )
    done = project.create(
        record_type="score:phase",
        subject="benchmark-phase-done",
        payload={"title": "Done", "ordinal": 2, "effort": "benchmark-effort"},
        body=("## Problem\n\nDone.\n\n## Approach\n\nDone.\n\n## Exit criteria\n\nDone.\n"),
    )
    project.update(done["id"], transition="in_progress")
    project.update(done["id"], transition="done")
    project.create(
        record_type="conductor:landing",
        subject="benchmark-phase-done",
        payload={
            "phase": "benchmark-phase-done",
            "effort": "benchmark-effort",
            "number": 8,
            "url": "https://example.invalid/pull/8",
            "head_sha": "def",
            "result": "success",
        },
    )
    finished = project.create(
        record_type="score:effort",
        subject="finished-effort",
        payload={"goal": "Ship the done phase", "kind": "deliver", "status": "open"},
    )
    finished_phase = project.create(
        record_type="score:phase",
        subject="finished-phase",
        payload={"title": "Finished", "ordinal": 1, "effort": finished["subject"]},
        body=("## Problem\n\nDone.\n\n## Approach\n\nDone.\n\n## Exit criteria\n\nDone.\n"),
    )
    project.update(finished_phase["id"], transition="in_progress")
    project.update(finished_phase["id"], transition="done")
    now = datetime(2026, 6, 1, tzinfo=timezone.utc)
    viewed = snapshot.load_snapshot(project, now=now, strict_refs=True)
    expected = [
        (
            f"{view.effort}: running {sum(task.status == 'running' for task in view.tasks)}, "
            f"ready {sum(task.status == 'ready' for task in view.tasks)}, "
            f"needs-you {len(view.needs_you)}"
        )
        for view in viewed.efforts
    ]
    assert status_lines(project, now) == expected
    assert status_count(project, now) == len(viewed.project_needs) + sum(
        len(view.needs_you) for view in viewed.efforts
    )


def test_status_matches_snapshot_counts_when_a_landing_is_corrected(fixture: Fixture) -> None:
    project = _project(fixture)
    landing = project.create(
        record_type="conductor:landing",
        subject="benchmark-phase-000",
        payload={
            "phase": "benchmark-phase-000",
            "effort": "benchmark-effort",
            "number": 7,
            "url": "https://example.invalid/pull/7",
            "head_sha": "abc",
            "result": "blocked",
        },
    )
    project.correct(landing["id"], payload={"result": "success"})
    now = datetime(2026, 6, 1, tzinfo=timezone.utc)
    viewed = snapshot.load_snapshot(project, now=now, strict_refs=True)
    assert status_count(project, now) == len(viewed.project_needs) + sum(
        len(view.needs_you) for view in viewed.efforts
    )


def test_a_correction_must_have_the_type_of_the_record_it_corrects(fixture: Fixture) -> None:
    project = _project(fixture)
    landing = project.create(
        record_type="conductor:landing",
        subject="benchmark-phase-000",
        payload={
            "phase": "benchmark-phase-000",
            "effort": "benchmark-effort",
            "number": 9,
            "url": "https://example.invalid/pull/9",
            "head_sha": "abc",
            "result": "blocked",
        },
    )
    with pytest.raises(StoreError, match=r"not 'score:phase'"):
        project.correct(landing["id"], record_type="score:phase", payload={})


def test_prepared_records_skip_only_the_identical_sequence(real_shape: Fixture) -> None:
    records = CountedRecords(_project(real_shape, read_only=True).records())
    with prepare_records(records):
        before = records.visits
        assert len(records_of_type(records, "score:phase")) == 270
        assert records.visits == before
        copied = CountedRecords(list(records))
        assert len(records_of_type(copied, "score:phase")) == 270
        assert copied.visits == len(records)
        with pytest.raises(PreparedRecordsError):
            records_of_type(copied[1:], "score:phase")


def test_select_records_matches_real_shape_python_filters(
    real_shape: Fixture, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _project(real_shape, read_only=True)
    records = project.records()
    counts = ReadCounts(monkeypatch)

    def check(query: RecordQuery, expected: list[Record]) -> None:
        before = counts.record_selects
        assert project.select_records(query) == expected
        assert counts.record_selects == before + 1

    types = ("score:phase", "score:work-item")
    check(RecordQuery(record_types=types), [r for r in records if r["record_type"] in types])
    check(
        RecordQuery(record_types=types, lifecycle_state="done"),
        [r for r in records if r["record_type"] in types and r["lifecycle_state"] == "done"],
    )
    for field in REFERENCE_FIELDS:
        subject = next(
            (value for r in records if isinstance(value := r["payload"].get(field), str)),
            real_shape.task,
        )
        check(
            RecordQuery(references=((field, subject),)),
            [
                r
                for r in records
                if r["payload"].get(field) == subject
                or (
                    field == "depends_on"
                    and isinstance(dependencies := r["payload"].get(field), list)
                    and subject in dependencies
                )
            ],
        )
    subject = real_shape.task
    check(
        RecordQuery(references_subject=subject),
        [r for r in records if any(r["payload"].get(f) == subject for f in REFERENCE_FIELDS)],
    )
    copied = tmp_path / "store"
    shutil.copytree(real_shape.root, copied)
    project = open_store(copied, store=copied / ".canon")
    counter = int(project.change_token()[32:], 16)
    body = project.get(real_shape.record_id).get("body")
    assert body is not None
    project.update(real_shape.record_id, body=f"{body}\n\nUpdated after the baseline.")
    check(
        RecordQuery(changed_after=counter),
        [r for r in project.records() if r["id"] == real_shape.record_id],
    )


# Captured with the list handler from main at 4929c5348.
LIST_GOLDEN_CASES = {
    "list-type": ("--type", "score:phase"),
    "list-state": ("--state", "planned"),
    "list-reference": ("--type", "score:work-item", "--where", "payload.phase=benchmark-phase-000"),
}


@pytest.mark.parametrize("name", LIST_GOLDEN_CASES)
def test_list_sql_filters_match_main(
    name: str, real_shape: Fixture, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["list", *LIST_GOLDEN_CASES[name], "--limit", "4"]
    args = canon_cli.build_parser().parse_args(argv, namespace=canon_cli.CanonArgs())
    args.root = real_shape.root
    args.store = str(real_shape.root / ".canon")
    assert canon_cli.cmd_list(args) == 0
    golden = GOLDENS / f"{name}.txt.gz"
    assert capsys.readouterr().out == gzip.decompress(golden.read_bytes()).decode()


@pytest.fixture
def fixture(tmp_path: Path) -> Fixture:
    return build_fixture(tmp_path / "store", 100)


def test_typed_cache_rejects_a_malformed_replacement(fixture: Fixture) -> None:
    project = _project(fixture, read_only=True)
    catalog = store.load_catalog(project, project.change_token())
    records = catalog.records
    task = next(record for record in records if record["record_type"] == "score:work-item")
    malformed: Record = {**task, "payload": {**task["payload"], "effort": None}}
    with prepare_records(records):
        parsed = read_work_item(task)
        for _ in range(2):
            with pytest.raises(RecordShapeError, match="effort"):
                read_work_item(malformed)
        assert read_work_item(task) is parsed
    with store.pinned(catalog):
        uncatalogued: Record = {**task, "id": "outside-catalog"}
        assert read_work_item(uncatalogued) is not read_work_item(uncatalogued)
        check = next(record for record in records if record["record_type"] == "tuner:check-run")
        run = read_check_run(check)
        override = read_check_run(check, run.write_order + 1)
        assert override.write_order == run.write_order + 1
        assert read_check_run(check) is run


def _project(fixture: Fixture, *, read_only: bool = False) -> Project:
    return open_store(fixture.root, store=fixture.root / ".canon", read_only=read_only)


def test_acceptance_queries_do_not_rescan_unrelated_check_runs(fixture: Fixture) -> None:
    records = _project(fixture, read_only=True).records()
    index = EvidenceIndex(records)
    counted = CountedRecords(index.check_runs)
    index.check_runs = counted
    acceptances = [r for r in records if r["record_type"] == "score:acceptance"]
    for acceptance in acceptances:
        assert len(acceptance_runs(index, acceptance)) == 3
        assert acceptance_latest(index, acceptance, None).holds
    assert counted.visits == 0


def test_requirement_derivation_bounds_full_record_visits(fixture: Fixture) -> None:
    records = CountedRecords(_project(fixture, read_only=True).records())
    statuses = requirement_status(records, "benchmark-phase-000")
    assert len(statuses) == 5
    assert all(status.status == "unverified" for status in statuses.values())
    assert records.visits <= 6 * len(records)


@pytest.mark.parametrize("name", ["status", "plan", "verification"])
def test_render_derives_each_phase_requirement_status_once(
    fixture: Fixture, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    records = views.load_records(_project(fixture, read_only=True))
    monkeypatch.chdir(fixture.root)
    profiler = cProfile.Profile()
    text = profiler.runcall(views.render_view, views.VIEWS[name], records)
    calls = sum(
        entry.callcount
        for entry in profiler.getstats()
        if entry.code is requirement_status.__code__
    )
    assert text
    if name == "verification":
        assert calls == 0
    else:
        assert "**R1**: unverified" in text
        assert calls == 1


def _light_phase(project: Project) -> None:
    phase = project.resolve("score:phase", "benchmark-phase-000")
    payload = dict(phase["payload"])
    payload["weight"] = "light"
    body = str(phase.get("body") or "")
    project.update(
        phase["id"],
        record_type="score:phase",
        payload=payload,
        body=body + "\n## Requirements\n\nR1: Task 1 produces its result.\n",
    )


def test_render_reads_a_new_snapshot_after_evidence_changes(fixture: Fixture) -> None:
    project = _project(fixture)
    _light_phase(project)
    before = views.render_view(views.VIEWS["status"], views.load_records(project))
    project.create(
        record_type="tuner:check-run",
        subject="later-passing-run",
        payload={
            "criterion_id": "R1",
            "revision": "benchmark-revision",
            "result": "pass",
            "effort": "benchmark-effort",
            "phase": "benchmark-phase-000",
            "method": "check",
            "signed_by": "",
        },
    )
    after = views.render_view(views.VIEWS["status"], views.load_records(project))
    assert "**R1**: unverified" in before
    assert "**R1**: verified" in after


def test_evidence_alias_lookup_preserves_input_order_and_duplicate_records(
    fixture: Fixture,
) -> None:
    project = _project(fixture)
    acceptance = next(r for r in project.records() if r["record_type"] == "score:work-item")
    project.create(
        record_type="tuner:check-run",
        subject="legacy-subject-run",
        payload={
            "phase": "p",
            "criterion_id": acceptance["subject"],
            "revision": "benchmark-revision",
            "result": "pass",
            "effort": "benchmark-effort",
            "method": "check",
            "signed_by": "",
        },
    )
    records = list(reversed(project.records()))
    expected = [
        r
        for r in records
        if r["record_type"] == "tuner:check-run"
        and r["payload"].get("criterion_id") in (acceptance["id"], acceptance["subject"])
    ]
    records.append(expected[0])
    expected.append(expected[0])
    assert acceptance_runs(EvidenceIndex(records), acceptance) == expected
    same_key: Record = {**acceptance, "subject": acceptance["id"]}
    assert acceptance_runs(EvidenceIndex(records), same_key) == [
        r for r in expected if r["payload"].get("criterion_id") == acceptance["id"]
    ]


def test_effort_filtered_render_ignores_another_efforts_correction(fixture: Fixture) -> None:
    project = _project(fixture)
    project.create(
        record_type="score:effort",
        subject="other-effort",
        payload={"goal": "Other work", "kind": "deliver"},
    )
    _light_phase(project)
    passed = project.create(
        record_type="tuner:check-run",
        subject="r1-pass",
        payload={
            "criterion_id": "R1",
            "revision": "benchmark-revision",
            "result": "pass",
            "effort": "benchmark-effort",
            "phase": "benchmark-phase-000",
            "method": "check",
            "signed_by": "",
        },
    )
    project.correct(
        passed["id"],
        payload={
            "criterion_id": "R1",
            "revision": "benchmark-revision",
            "result": "fail",
            "effort": "other-effort",
            "phase": "benchmark-phase-000",
            "method": "check",
            "signed_by": "",
        },
    )
    records = views.load_records(project)
    scoped = views.render_view(views.VIEWS["status"], records, effort="benchmark-effort")
    unscoped = views.render_view(views.VIEWS["status"], records)
    assert "**R1**: unverified" in scoped
    assert "**R1**: unverified" in unscoped


def _specification(record_id: str, requirements: list[str]) -> Record:
    requirement_ids: list[JsonValue] = []
    for requirement in requirements:
        requirement_ids.append(requirement)
    payload: JsonObject = {
        "phase": "benchmark-phase-000",
        "effort": "benchmark-effort",
        "requirements": requirement_ids,
    }
    return {
        "id": record_id,
        "record_type": "score:specification",
        "subject": "benchmark-spec",
        "payload": payload,
        "lifecycle_state": "active",
        "relationships": {},
        "revision": "1",
        "recorded_at": "2026-12-01T00:00:00+00:00",
    }


def test_specification_timestamp_ties_follow_record_id(fixture: Fixture) -> None:
    records = _project(fixture, read_only=True).records()
    first = _specification("z-specification", ["R7"])
    second = _specification("a-specification", ["R8"])
    remaining = [r for r in records if r["record_type"] != "score:specification"]
    assert list(requirement_status([*remaining, first, second], "benchmark-phase-000")) == ["R7"]
    assert list(requirement_status([*remaining, second, first], "benchmark-phase-000")) == ["R7"]


def test_assessment_timestamp_ties_follow_record_id(fixture: Fixture) -> None:
    project = _project(fixture)
    payload = {
        "phase": "benchmark-phase-000",
        "effort": "benchmark-effort",
        "requirement": "R1",
        "next": "execute",
        "confidence": "high",
    }
    stamp = "2026-12-01T00:00:00+00:00"

    def assessment(record_id: str, status: str) -> Record:
        return {
            "id": record_id,
            "record_type": "conductor:assessment",
            "subject": record_id,
            "payload": {**payload, "status": status},
            "lifecycle_state": "active",
            "relationships": {},
            "revision": record_id,
            "recorded_at": stamp,
        }

    first = assessment("a-assessment", "failed")
    second = assessment("z-assessment", "blocked")
    remaining = [r for r in project.records() if r["record_type"] != "conductor:assessment"]
    assert (
        requirement_status([*remaining, first, second], "benchmark-phase-000")["R1"].assessed
        == "blocked"
    )
    assert (
        requirement_status([*remaining, second, first], "benchmark-phase-000")["R1"].assessed
        == "blocked"
    )


@pytest.mark.parametrize("excluded", ["corrected", "superseded"])
def test_requirement_index_uses_current_phase_from_full_snapshot(
    fixture: Fixture, excluded: str
) -> None:
    records = _project(fixture, read_only=True).records()
    phase = next(r for r in records if r["record_type"] == "score:phase")
    first: Record = {
        **phase,
        "id": "a-phase",
        "payload": {**phase["payload"], "weight": "light"},
        "body": "## Requirements\nR7: Current requirement",
    }
    second: Record = {
        **first,
        "id": "z-phase",
        "lifecycle_state": "superseded" if excluded == "superseded" else "in_progress",
        "body": "## Requirements\nR8: Excluded requirement",
    }
    template = next(r for r in records if r["record_type"] == "tuner:check-run")
    correction: Record = {
        **template,
        "id": "mem-correction",
        "relationships": {"corrects": [second["id"]]} if excluded == "corrected" else {},
    }
    remaining = [r for r in records if r["id"] not in (phase["id"], correction["id"])]
    assert list(
        requirement_status([*remaining, first, second, correction], "benchmark-phase-000")
    ) == ["R7"]


def test_fixture_writes_ignore_parent_store_selection(
    fixture: Fixture, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sentinel = build_fixture(tmp_path / "sentinel", 100)
    sentinel_project = _project(sentinel, read_only=True)
    before = sentinel_project.change_token()
    monkeypatch.setenv("CANON_STORE", str(sentinel.root / ".canon"))
    project = _project(fixture)
    record = project.create(
        record_type="tuner:check-run",
        subject="fixture-only-run",
        payload={
            "phase": "p",
            "criterion_id": "fixture-isolation",
            "revision": "benchmark-revision",
            "result": "pass",
            "effort": "benchmark-effort",
            "method": "check",
            "signed_by": "",
        },
    )
    assert project.get(record["id"])["subject"] == "fixture-only-run"
    assert len(project.records()) == fixture.records + 1
    assert sentinel_project.change_token() == before
    assert len(sentinel_project.records()) == sentinel.records


def _refuse_full_read(_target: Project) -> list[Record]:
    raise AssertionError("refresh read every record")


def test_real_shape_dashboard_refresh_reads_only_the_changed_record(
    real_shape: Fixture,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    copied = tmp_path / "store"
    shutil.copytree(real_shape.root, copied)
    project = open_store(copied, store=copied / ".canon")
    counts = ReadCounts(monkeypatch)
    store.load_catalog(project, project.change_token())
    project.create(
        record_type="composer:idea",
        subject="refresh-probe",
        payload={
            "effort": project.list("score:effort")[0]["subject"],
            "status": "open",
            "kind": "deliver",
        },
        body="## Problem\n\nP",
    )
    token = project.change_token()
    counts.record_selects = 0
    counts.token_rows = 0
    with monkeypatch.context() as refusing:
        refusing.setattr(Project, "records", _refuse_full_read)
        started = perf_counter()
        refreshed = store.load_catalog(project, token)
        elapsed = perf_counter() - started
    with capsys.disabled():
        print(f"\ndashboard catalog refresh after one write: {elapsed:.2f}s")
    assert counts.record_selects == 1
    assert counts.token_rows == 0
    assert refreshed.token == token
    store._catalog_cache.clear()
    cold = store.load_catalog(project, token)
    assert refreshed.records == cold.records
    assert refreshed.skipped == cold.skipped
