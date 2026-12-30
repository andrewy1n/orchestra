from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from canon_support import create, make_project
from conftest import git
from fastapi.testclient import TestClient

from dashboard.backend.server import schemas
from dashboard.backend.server.app import create_app
from orchestra.canon.errors import StoreError
from orchestra.canon.project import Project
from orchestra.canon.sections import body_sections
from orchestra.canon.types import JsonObject
from orchestra.conductor.verification.levels.records import new_check_run, write_check_runs
from orchestra.config.project_config import CheckSpec, load_project_config
from orchestra.score.facts.detail_facts import PHASE_TYPE
from orchestra.score.planning.artifact_records import publish
from orchestra.score.planning.blueprint import compute_contract_sha256
from orchestra.score.planning.phase import current_phase_model
from orchestra.tuner.evidence.levels import CheckResult
from orchestra.views.read.blueprint import ArtifactPin, phase_blueprint
from orchestra.views.read.records import list_records, records_by_effort
from orchestra.views.read.store import catalog_records

EFFORT = "alpha"
PHASE = "p1"
POLICY = """\
[verify.unit]
runner = ["true", "{tests}", "{report}"]

[checks.tests]
kind = "dynamic"
command = "true"

[checks.review]
kind = "review"
plugin = "review"

[levels.phase]
trigger = "phase-verify"
budget = 60
checks = ["tests", "review"]
"""
CONTRACT = """\
## Contract

### Requirements

- **R1:** One.
- **R2:** Two.

### Proof intent

- R1: A test for one.
- R2: A test for two.

### Non-goals

- No pages.

## Implementation Plan

### Touchpoints

- `a.py`
"""
BARE_CONTRACT = (
    "## Contract\n\n- **R1:** One.\n- **R2:** Two.\n\n## Implementation Plan\n\nBuild.\n"
)
PHASE_BODY = "## Problem\n\nP\n\n## Approach\n\nA\n\n## Exit criteria\n\nE\n\n## Landing\n"
BARE_BODY = "## Problem\n\nP\n\n## Approach\n\nA\n\n## Exit criteria\n\nE\n"
OUTCOME = """
## Outcome

### Landed

- The API.

### Deviations

- none

### Deferred

- The pages.

### Met exit criteria

- The API returns the blueprint.
"""


@pytest.fixture
def project(tmp_path: Path) -> Project:
    project = make_project(tmp_path / "repo")
    root = project.project_root
    (root / "orchestra.toml").write_text(POLICY, encoding="utf-8")
    git(root, "add", "orchestra.toml")
    git(root, "commit", "-qm", "base")
    git(root, "branch", "-M", "main")
    git(root, "worktree", "add", "-q", "-b", f"phase/{PHASE}", str(_worktree(project)))
    create(project, "score:effort", EFFORT, {"goal": "Ship", "kind": "deliver"})
    return project


def _worktree(project: Project) -> Path:
    return project.project_root / ".worktrees" / PHASE


def _phase(
    project: Project,
    subject: str = PHASE,
    *,
    body: str = PHASE_BODY,
    states: tuple[str, ...] = ("in_progress",),
    ordinal: int = 1,
    milestone: str | None = None,
) -> None:
    payload: JsonObject = {"title": subject.upper(), "ordinal": ordinal, "effort": EFFORT}
    if milestone is not None:
        payload["milestone"] = milestone
    record = create(project, "score:phase", subject, payload, body)
    for state in states:
        record = project.update(record["id"], transition=state)


def _blueprint(project: Project, contract: str = CONTRACT) -> None:
    create(
        project,
        "score:blueprint",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "domain": "general",
            "requirements": ["R1", "R2"],
            "artifacts": ["design/contract.md"],
            "protected_paths": [],
            "template_version": 1,
            "contract_sha256": compute_contract_sha256(body_sections(contract)["Contract"]),
        },
        contract,
    )


def _item(
    project: Project,
    subject: str,
    requirement: str,
    *,
    depends_on: tuple[str, ...] = (),
    states: tuple[str, ...] = ("in_progress", "done"),
) -> None:
    record = create(
        project,
        "score:work-item",
        subject,
        {
            "title": subject,
            "assignee": "agent",
            "effort": EFFORT,
            "phase": PHASE,
            "requirements": [requirement],
            "depends_on": list(depends_on),
        },
    )
    for state in states:
        record = project.update(record["id"], transition=state)


def _head(project: Project) -> str:
    return git(_worktree(project), "rev-parse", "HEAD").stdout.strip()


def _commit(project: Project, path: str) -> str:
    target = _worktree(project) / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("change\n", encoding="utf-8")
    git(_worktree(project), "add", "-f", path)
    git(_worktree(project), "commit", "-qm", path)
    return _head(project)


def _recorded_check(
    project: Project,
    check_id: str,
    revision: str,
    result: CheckResult = "pass",
    trigger: str = "phase-verify",
) -> str:
    spec = load_project_config(project.project_root).checks.get(check_id)
    if spec is None:
        spec = CheckSpec(id=check_id, kind="dynamic", command="true")
    return write_check_runs(
        project,
        [
            new_check_run(
                phase=PHASE,
                effort=EFFORT,
                check=spec,
                trigger=trigger,
                levels=("phase",),
                revision=revision,
                result=result,
            )
        ],
    )[0]["id"]


def _check(
    project: Project, check: str, revision: str, result: str = "pass", trigger: str = "phase-verify"
) -> str:
    review = check == "review"
    return create(
        project,
        "tuner:check-run",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "criterion_id": f"{PHASE}-{check}",
            "check": check,
            "trigger": trigger,
            "revision": revision,
            "result": result,
            "method": "review" if review else "check",
            "evidence_kind": "review" if review else "integration",
            "signed_by": "",
            "runner": "orchestra",
        },
    )["id"]


def _repair(project: Project, number: int, outcome: str, base: str, result: str) -> None:
    create(
        project,
        "conductor:repair-pass",
        f"{PHASE}-r{number}",
        {
            "phase": PHASE,
            "effort": EFFORT,
            "round": number,
            "base_revision": base,
            "result_revision": result,
            "lanes": ["core"],
            "failure_fingerprints": ["f"],
            "outcome": outcome,
        },
        "## Summary\n\nFixed.\n",
    )


def _landing(project: Project, head: str) -> None:
    create(
        project,
        "conductor:landing",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "number": 7,
            "url": "https://github.com/o/r/pull/7",
            "head_sha": head,
            "result": "success",
        },
    )


def _detail(project: Project) -> schemas.PhaseDetail:
    response = TestClient(create_app(project)).get(f"/api/phase?effort={EFFORT}&phase={PHASE}")
    assert response.status_code == 200, response.text
    return schemas.PhaseResponse.model_validate(response.json()).detail


def _blueprint_of(project: Project) -> schemas.PhaseBlueprint:
    blueprint = _detail(project).blueprint
    assert blueprint is not None
    return blueprint


def test_phase_api_returns_nested_lines_and_a_proof_intent_shared_by_two_requirements(
    project: Project,
) -> None:
    contract = CONTRACT.replace(
        "- **R2:** Two.\n", "- **R2:** Two.\n  Wrapped.\n  - First case.\n  - Second case.\n"
    ).replace("- R1: A test for one.\n- R2: A test for two.\n", "- R1, R2: One walk test.\n")
    _phase(project)
    _blueprint(project, contract)

    one, two = _blueprint_of(project).requirements

    assert (one.text, two.text) == ("One.", "Two.\nWrapped.\n- First case.\n- Second case.")
    assert (one.proof_intent, two.proof_intent) == ("One walk test.", "One walk test.")


def _results(blueprint: schemas.PhaseBlueprint) -> dict[str, tuple[str, str]]:
    return {check.name: (check.run.id, check.run.result) for check in blueprint.checks}


def _named(checks: list[schemas.HeadCheck]) -> list[tuple[str, str, str]]:
    return [(check.name, check.run.id, check.run.result) for check in checks]


def test_phase_api_returns_the_blueprint_of_a_phase_with_two_waves_and_a_repair_round(
    project: Project,
) -> None:
    _phase(project)
    _blueprint(project)
    _item(project, "a", "R1")
    _item(project, "b", "R2", depends_on=("a",), states=("in_progress",))
    _item(project, "dropped", "R2", states=("withdrawn",))
    old = _head(project)
    old_tests = _check(project, "tests", old, "fail")
    head = _commit(project, "fix.txt")
    create(
        project,
        "conductor:repair-pass",
        f"{PHASE}-r1",
        {
            "phase": PHASE,
            "effort": EFFORT,
            "round": 1,
            "base_revision": old,
            "result_revision": head,
            "lanes": ["core", "checks"],
            "duration_s": 12.5,
            "failure_fingerprints": ["f"],
            "outcome": "repaired",
        },
        "## Summary\n\nFixed.\n",
    )
    _check(project, "tests", head, "fail")
    tests = _check(project, "tests", head)
    review = _check(project, "review", head, "fail")
    lint = _check(project, "lint", old)
    _check(project, "tests", head, "fail", trigger="task-close")

    blueprint = _blueprint_of(project)

    assert [row.model_dump() for row in blueprint.requirements] == [
        {
            "id": "R1",
            "text": "One.",
            "proof_intent": "A test for one.",
            "status": "built",
            "work_items": ["a"],
        },
        {
            "id": "R2",
            "text": "Two.",
            "proof_intent": "A test for two.",
            "status": "building",
            "work_items": ["b"],
        },
    ]
    assert blueprint.non_goals == "- No pages."
    assert blueprint.implementation_plan == "### Touchpoints\n\n- `a.py`"
    assert blueprint.artifacts == ["design/contract.md"]
    assert [row.model_dump() for row in blueprint.waves] == [
        {"wave": 1, "work_items": ["a"]},
        {"wave": 2, "work_items": ["b"]},
    ]
    [repair] = blueprint.repair_rounds
    assert repair.model_dump(exclude={"before", "after"}) == {
        "round": 1,
        "outcome": "repaired",
        "base_revision": old,
        "result_revision": head,
        "lanes": ["core", "checks"],
        "duration_s": 12.5,
    }
    assert _named(repair.before) == [("lint", lint, "pass"), ("tests", old_tests, "fail")]
    assert _named(repair.after) == [("review", review, "fail"), ("tests", tests, "pass")]
    assert blueprint.checks_revision == head
    assert _results(blueprint) == {"review": (review, "fail"), "tests": (tests, "pass")}
    assert blueprint.outcome is None


def test_each_repair_round_reports_phase_checks_at_its_base_and_result_revisions(
    project: Project,
) -> None:
    _phase(project)
    _blueprint(project)
    base = _head(project)
    tests_base = _recorded_check(project, "tests", base, "fail")
    review_base = _recorded_check(project, "review", base)
    middle = _commit(project, "middle.txt")
    _recorded_check(project, "tests", middle, "fail")
    tests_middle = _recorded_check(project, "tests", middle)
    review_middle = _recorded_check(project, "review", middle, "fail")
    _recorded_check(project, "tests", middle, "fail", "task-close")
    later = _commit(project, "later.txt")
    lint_later = _recorded_check(project, "lint", later, "fail")
    tests_later = _recorded_check(project, "tests", later)
    _recorded_check(project, "tests", "deadbeefdeadbeef", "fail")
    _recorded_check(project, "tests", "", "fail")
    _repair(project, 1, "partial", base, middle)
    _repair(project, 2, "stalled", later, "")

    first, second = _blueprint_of(project).repair_rounds

    assert (first.round, first.base_revision, first.result_revision) == (1, base, middle)
    assert _named(first.before) == [
        ("review", review_base, "pass"),
        ("tests", tests_base, "fail"),
    ]
    assert _named(first.after) == [
        ("review", review_middle, "fail"),
        ("tests", tests_middle, "pass"),
    ]
    assert (second.round, second.base_revision, second.result_revision) == (2, later, "")
    assert _named(second.before) == [
        ("lint", lint_later, "fail"),
        ("tests", tests_later, "pass"),
    ]
    assert second.after == []


def test_repair_rounds_are_returned_in_round_order(project: Project) -> None:
    _phase(project)
    _blueprint(project)
    _repair(project, 2, "stalled", "bbbbbbb", "ccccccc")
    _repair(project, 1, "partial", "aaaaaaa", "bbbbbbb")

    rounds = _blueprint_of(project).repair_rounds

    assert [(row.round, row.outcome) for row in rounds] == [(1, "partial"), (2, "stalled")]


def test_a_code_commit_after_review_leaves_no_checks_at_the_head(project: Project) -> None:
    _phase(project)
    _blueprint(project)
    _check(project, "review", _head(project))
    head = _commit(project, "late.txt")

    blueprint = _blueprint_of(project)

    assert blueprint.checks_revision == head
    assert blueprint.checks == []


def test_a_phase_without_a_landing_section_renders_without_a_checks_head(
    project: Project,
) -> None:
    _phase(project, body=BARE_BODY)
    _blueprint(project)
    head = _head(project)
    _check(project, "review", head)

    blueprint = _blueprint_of(project)

    assert blueprint.checks_revision is None
    assert blueprint.checks == []


def test_an_unresolved_head_is_reported_as_unknown(project: Project) -> None:
    _phase(project)
    _blueprint(project)
    _check(project, "review", _head(project))
    git(project.project_root, "worktree", "remove", "--force", str(_worktree(project)))
    git(project.project_root, "branch", "-D", f"phase/{PHASE}")

    blueprint = _blueprint_of(project)

    assert blueprint.checks_revision is None
    assert blueprint.checks == []


def test_a_done_phase_reads_checks_for_its_landed_head(project: Project) -> None:
    _phase(project, body=PHASE_BODY + OUTCOME, states=("in_progress", "done"))
    _blueprint(project)
    _item(project, "a", "R1")
    landed = _commit(project, "late.txt")
    review = _check(project, "review", landed)
    _landing(project, landed)
    git(project.project_root, "worktree", "remove", "--force", str(_worktree(project)))

    blueprint = _blueprint_of(project)

    assert blueprint.checks_revision == landed
    assert _results(blueprint) == {"review": (review, "pass")}
    assert blueprint.requirements[0].status == "proven"
    assert blueprint.outcome == schemas.PhaseOutcome(
        landed="- The API.",
        deviations="- none",
        deferred="- The pages.",
        met_exit_criteria="- The API returns the blueprint.",
    )


def test_a_blueprint_without_contract_subsections_returns_empty_text(project: Project) -> None:
    _phase(project)
    _blueprint(project, BARE_CONTRACT)

    blueprint = _blueprint_of(project)

    assert [(row.text, row.proof_intent) for row in blueprint.requirements] == [
        ("One.", ""),
        ("Two.", ""),
    ]
    assert blueprint.non_goals == ""
    assert blueprint.waves == []


def test_phase_api_returns_no_blueprint_for_a_phase_without_one(project: Project) -> None:
    _phase(project, body=PHASE_BODY + OUTCOME)
    _item(project, "a", "R1")

    detail = _detail(project)

    assert detail.blueprint is None
    assert [task.subject for task in detail.tasks] == ["a"]


def test_snapshot_returns_milestone_criteria_and_phase_outcomes(project: Project) -> None:
    create(
        project,
        "score:milestone",
        "m1",
        {"title": "Read models", "ordinal": 1, "effort": EFFORT},
        "## Goal\n\nThe dashboard reads blueprints.\n\n## Exit criteria\n\n"
        "- The API returns the blueprint.\n- The page shows the\n  blueprint.\n",
    )
    _phase(project, body=PHASE_BODY + OUTCOME, states=("in_progress", "done"), milestone="m1")
    _phase(project, "p2", states=(), ordinal=2, milestone="m1")
    withdrawn = (
        PHASE_BODY + "\n## Outcome\n\n### Met exit criteria\n\n- The page shows the blueprint."
    )
    _phase(project, "p3", body=withdrawn, states=("withdrawn",), ordinal=3, milestone="m1")

    response = TestClient(create_app(project)).get("/api/snapshot")

    assert response.status_code == 200, response.text
    [effort] = schemas.SnapshotResponse.model_validate(response.json()).efforts
    [milestone] = effort.milestones
    assert milestone.goal == "The dashboard reads blueprints."
    assert [(row.text, row.met) for row in milestone.exit_criteria] == [
        ("The API returns the blueprint.", True),
        ("The page shows the blueprint.", False),
    ]
    assert [(row.subject, row.state, row.outcome is None) for row in milestone.phases] == [
        ("p1", "done", False),
        ("p2", "planned", True),
    ]
    assert milestone.phases[0].outcome is not None
    assert milestone.phases[0].outcome.deferred == "- The pages."


def test_snapshot_reads_milestone_goal_apart_from_phase_outcome(project: Project) -> None:
    create(
        project,
        "score:milestone",
        "m1",
        {"title": "Read models", "ordinal": 1, "effort": EFFORT},
        "## Goal\n\nCarry the milestone purpose.\n\n"
        "## Outcome\n\nSchema still stores this heading.\n\n"
        "## Exit criteria\n\n- The API returns the blueprint.\n",
    )
    _phase(project, body=PHASE_BODY + OUTCOME, states=("in_progress", "done"), milestone="m1")

    client = TestClient(create_app(project))
    response = client.get("/api/snapshot")

    assert response.status_code == 200, response.text
    payload = response.json()
    [effort] = schemas.SnapshotResponse.model_validate(payload).efforts
    [milestone] = effort.milestones
    assert milestone.goal == "Carry the milestone purpose."
    assert milestone.phases[0].outcome is not None
    assert milestone.phases[0].outcome.landed == "- The API."
    raw = payload["efforts"][0]["milestones"][0]
    assert raw["goal"] == "Carry the milestone purpose."
    assert "outcome" not in raw
    assert raw["phases"][0]["outcome"]["landed"] == "- The API."

    document = client.get("/openapi.json").json()
    row = document["components"]["schemas"]["MilestoneRow"]
    assert row["properties"]["goal"]["type"] == "string"
    assert "goal" in row["required"]
    assert "outcome" not in row["properties"]
    assert "outcome" in document["components"]["schemas"]["MilestonePhase"]["properties"]
    committed = json.loads(
        (Path(__file__).resolve().parents[2] / "dashboard/frontend/openapi.json").read_text()
    )
    committed_row = committed["components"]["schemas"]["MilestoneRow"]
    assert committed_row["properties"]["goal"]["type"] == "string"
    assert "goal" in committed_row["required"]
    types = (
        Path(__file__).resolve().parents[2] / "dashboard/frontend/src/api-types.ts"
    ).read_text()
    block = re.search(r"MilestoneRow: \{(?P<body>.*?)\n        \};", types, re.S)
    assert block is not None
    assert "goal: string;" in block.group("body")
    assert "outcome:" not in block.group("body")


def test_contract_diagrams_come_from_a_diagrams_subsection_and_requirement_text(
    project: Project,
) -> None:
    contract = CONTRACT.replace(
        "- **R1:** One.\n",
        "- **R1:** One.\n\n  ```mermaid\n  flowchart LR\n    one --> two\n  ```\n",
    ).replace(
        "## Implementation Plan",
        "### Diagrams\n\n```mermaid\nsequenceDiagram\n  A->>B: hi\n```\n\n"
        "```python\nprint(1)\n```\n\n## Implementation Plan",
    )
    _phase(project)
    _blueprint(project, contract)

    blueprint = _blueprint_of(project)

    assert blueprint.diagrams == [
        "flowchart LR\n  one --> two",
        "sequenceDiagram\n  A->>B: hi",
    ]


def _pinned_blueprint(project: Project, pins: list[str], contents: dict[str, bytes]) -> None:
    create(
        project,
        "score:blueprint",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "domain": "general",
            "requirements": ["R1", "R2"],
            "artifact_pins": pins,
            "protected_paths": [],
            "template_version": 1,
            "contract_sha256": compute_contract_sha256(
                body_sections(CONTRACT)["Contract"], pinned_contents=contents
            ),
        },
        CONTRACT,
    )


def _pin_details(project: Project) -> tuple[ArtifactPin, ...]:
    records = catalog_records(project)
    phase = current_phase_model(
        PHASE, records_by_effort(list_records(project, PHASE_TYPE)).get(EFFORT, [])
    )
    assert phase is not None
    blueprint = phase_blueprint(project, records, phase, [], None)
    assert blueprint is not None
    return blueprint.artifact_pins


def test_pin_details_name_the_pinned_and_the_latest_revision(project: Project) -> None:
    _phase(project)
    pinned = publish(project, "page", Path("page.md"), b"old", title="Page")["id"]
    latest = publish(project, "page", Path("page.md"), b"new", supersedes=pinned)["id"]
    current = publish(project, "shot", Path("shot.svg"), b"<svg/>", title="Shot")["id"]
    _pinned_blueprint(project, [pinned, current], {pinned: b"old", current: b"<svg/>"})

    assert _pin_details(project) == (
        ArtifactPin(pinned, "page", "Page", "markdown", latest, 2),
        ArtifactPin(current, "shot", "Shot", "svg", current, 1),
    )


def test_a_blueprint_without_pins_has_no_pin_details(project: Project) -> None:
    _phase(project)
    _blueprint(project)

    assert _pin_details(project) == ()


def test_a_pin_that_names_no_artifact_revision_fails_the_blueprint_read(project: Project) -> None:
    _phase(project)
    pin = publish(project, "page", Path("page.md"), b"a")["id"]
    _pinned_blueprint(project, [pin], {pin: b"a"})
    with closing(sqlite3.connect(project.store_path / "canon.db")) as db, db:
        db.execute("DELETE FROM records WHERE record_id = ?", (pin,))

    with pytest.raises(StoreError, match=f"{PHASE} pins {pin}"):
        _pin_details(project)
