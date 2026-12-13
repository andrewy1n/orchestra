from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

import pytest

import orchestra.canon.project
import orchestra.canon.record
from evals.planner.__main__ import main
from evals.planner.fixture import call_fixture
from orchestra.canon.backend import open_backend
from orchestra.canon.modules import discover
from orchestra.canon.project import Project, open_store
from orchestra.canon.sync import init_store
from orchestra.canon.types import JsonObject, Record
from orchestra.tools import run_subprocess
from orchestra.tools.git import Git

BEFORE = "2024-01-01T00:00:00+00:00"
PLAN_TIME = "2024-02-01T00:00:00+00:00"
AFTER = "2024-03-01T00:00:00+00:00"
MENTIONED = ".orchestra/artifacts/target/present.md"
ABSENT = "docs/plans/milestone/absent.md"


def outline(approach: str) -> str:
    return f"## Problem\nNeed it.\n## Approach\n{approach}\n## Exit criteria\nDone.\n"


FIRST_BLUEPRINT = "## Contract\nFirst.\n## Implementation Plan\nBuild.\n"


@dataclass
class Clock:
    time: str = BEFORE

    def __call__(self) -> str:
        return self.time


@dataclass(frozen=True)
class Seeded:
    repo: Path
    cases: Path
    base: str
    store: Project
    clock: Clock


def git(repo: Path, *args: str, date: str = BEFORE) -> str:
    env = {**os.environ, "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date}
    return Git(repo, env=env).text(*args).strip()


def commit(repo: Path, path: str, date: str) -> str:
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(date)
    git(repo, "add", "-A", date=date)
    git(repo, "commit", "-qm", date, date=date)
    return git(repo, "rev-parse", "HEAD")


def create(
    store: Project, record_type: str, subject: str, payload: JsonObject, body: str = ""
) -> Record:
    return store.create(record_type=record_type, subject=subject, payload=payload, body=body)


def phase_payload(title: str, milestone: str | None = "milestone") -> JsonObject:
    payload: JsonObject = {"title": title, "ordinal": 1, "effort": "effort"}
    if milestone is not None:
        payload["milestone"] = milestone
    return payload


def blueprint(store: Project, subject: str, body: str) -> Record:
    payload: JsonObject = {
        "phase": "target",
        "effort": "effort",
        "domain": "general",
        "requirements": ["R1"],
        "template_version": 1,
        "contract_sha256": "sha256:0",
    }
    return create(store, "score:blueprint", subject, payload, body)


def component(store: Project, subject: str, body: str) -> Record:
    payload: JsonObject = {"area": "core", "module_prefixes": ["pkg"]}
    return create(store, "composer:component", subject, payload, body)


COMPONENT_BODY = "## Responsibility\nOwns it.\n"


@pytest.fixture
def seeded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Seeded:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "t")
    commit(repo, "early.txt", "2023-12-01T00:00:00+00:00")
    base = commit(repo, MENTIONED, PLAN_TIME)
    commit(repo, ABSENT, AFTER)

    clock = Clock()
    monkeypatch.setattr(orchestra.canon.project, "now", clock)
    monkeypatch.setattr(orchestra.canon.record, "now", clock)
    path = tmp_path / "store"
    backend = open_backend(path)
    installed = discover()
    init_store(backend, sorted(installed), installed)
    monkeypatch.setenv("CANON_STORE", str(path))
    store = open_store(repo)

    create(store, "score:effort", "effort", {"goal": "Ship"})
    create(store, "score:effort", "unrelated", {"goal": "Other"})
    create(
        store,
        "score:milestone",
        "milestone",
        {"title": "M", "ordinal": 1, "effort": "effort"},
        "## Goal\nShipped.\n## Exit criteria\nDone.\n",
    )
    first = create(
        store, "score:phase", "target", phase_payload("Old"), outline("Superseded approach.")
    )
    create(store, "score:phase", "sibling", phase_payload("Sibling"), outline("Beside."))
    create(store, "score:phase", "outsider", phase_payload("Outsider", None), outline("Away."))
    old_component = component(store, "kernel", COMPONENT_BODY)
    create(
        store,
        "score:standing-constraint",
        "retired-rule",
        {"area": "core", "rule": "Retired.", "check": "Never.", "retired": True},
        "## Basis\nRetired before the plan.\n",
    )

    clock.time = "2024-01-15T00:00:00+00:00"
    current = store.supersede(first["id"], body=outline(f"Read `{MENTIONED}` and {ABSENT}."))

    clock.time = PLAN_TIME
    original = blueprint(store, "target-blueprint", FIRST_BLUEPRINT)
    store.update(current["record"]["id"], body=outline("A revision recorded in the same second."))

    clock.time = AFTER
    store.supersede(original["id"], body="## Contract\nSecond.\n## Implementation Plan\nB.\n")
    backend.delete_record("score:blueprint", original["id"])
    store.update(current["record"]["id"], transition="in_progress")
    store.supersede(old_component["id"], body="## Responsibility\nRewritten.\n")
    backend.delete_record("composer:component", old_component["id"])
    component(store, "late", COMPONENT_BODY)
    create(
        store,
        "score:work-item",
        "target-task",
        {"title": "T", "phase": "target", "effort": "effort", "assignee": "subagent"},
        "## Description\nWork.\n",
    )
    return Seeded(repo, tmp_path / "cases", base, store, clock)


def freeze(seeded: Seeded, phase: str = "target", case_id: str = "one", *flags: str) -> int:
    argv = ["freeze", phase, "--case-id", case_id, "--repo", str(seeded.repo)]
    return main(
        [*argv, "--cases", str(seeded.cases), *flags], run=run_subprocess, confirm=lambda _: False
    )


def frozen_records(folder: Path) -> list[JsonObject]:
    records: list[JsonObject] = json.loads((folder / "records.json").read_text())
    return records


def test_freeze_holds_only_the_revisions_active_at_the_first_blueprint(seeded: Seeded) -> None:
    before = seeded.store.change_token()
    assert freeze(seeded) == 0
    assert seeded.store.change_token() == before

    folder = seeded.cases / "one"
    records = frozen_records(folder)
    assert sorted((str(r["record_type"]), str(r["subject"])) for r in records) == [
        ("composer:component", "kernel"),
        ("score:effort", "effort"),
        ("score:milestone", "milestone"),
        ("score:phase", "sibling"),
        ("score:phase", "target"),
    ]
    by_subject = {record["subject"]: record for record in records}
    assert by_subject["target"]["body"] == outline(f"Read `{MENTIONED}` and {ABSENT}.")
    assert by_subject["target"]["lifecycle_state"] == "planned"
    assert by_subject["kernel"]["body"] == COMPONENT_BODY
    assert by_subject["kernel"]["lifecycle_state"] == "active"
    assert (folder / "blueprint.md").read_text() == FIRST_BLUEPRINT
    assert json.loads((folder / "case.json").read_text()) == {
        "phase": "target",
        "plan_time": PLAN_TIME,
        "base_revision": seeded.base,
        "deviations": [],
    }


def test_frozen_records_seed_the_call_fixture(seeded: Seeded) -> None:
    assert freeze(seeded) == 0
    records = frozen_records(seeded.cases / "one")
    with call_fixture(seeded.repo, seeded.base, records, plan_time=PLAN_TIME) as (_, env):
        copy = open_store(seeded.repo, store=env["CANON_STORE"], read_only=True)
        assert len(copy.records()) == len(records)


def test_artifacts_missing_from_the_base_tree_are_reported(
    seeded: Seeded, capsys: pytest.CaptureFixture[str]
) -> None:
    assert freeze(seeded) == 0
    out = capsys.readouterr().out
    assert f"missing from base tree: {ABSENT}\n" in out
    assert MENTIONED not in out


def test_phase_with_no_blueprint_exits_1_and_names_it(
    seeded: Seeded, capsys: pytest.CaptureFixture[str]
) -> None:
    assert freeze(seeded, "sibling") == 1
    assert "'sibling' has no blueprint" in capsys.readouterr().err
    assert not (seeded.cases / "one").exists()


def test_existing_case_is_kept_unless_forced(
    seeded: Seeded, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = seeded.cases / "one"
    folder.mkdir(parents=True)
    (folder / "case.json").write_text("mine")
    assert freeze(seeded) == 1
    assert "case already exists" in capsys.readouterr().err
    assert [path.name for path in folder.iterdir()] == ["case.json"]
    assert (folder / "case.json").read_text() == "mine"

    assert freeze(seeded, "target", "one", "--force") == 0
    assert json.loads((folder / "case.json").read_text())["phase"] == "target"


@pytest.mark.parametrize("case_id", ["..", "nested/case", ""])
def test_case_id_outside_the_case_folder_is_refused(seeded: Seeded, case_id: str) -> None:
    assert freeze(seeded, "target", case_id, "--force") == 1
    assert not seeded.cases.exists()


def test_main_with_no_commit_before_plan_time_exits_1(
    seeded: Seeded, capsys: pytest.CaptureFixture[str]
) -> None:
    git(seeded.repo, "checkout", "-q", "--orphan", "fresh")
    git(seeded.repo, "commit", "-qm", "new", date=AFTER)
    git(seeded.repo, "branch", "-q", "-M", "main")
    assert freeze(seeded) == 1
    assert "no commit at or before" in capsys.readouterr().err
    assert not (seeded.cases / "one").exists()
