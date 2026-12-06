from __future__ import annotations

import dataclasses
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest
from canon_support import create
from conductor_support import write_policy
from conftest import git, make_git_repo
from test_workflow_phase_progress import BODY, EFFORT, _project, _review

from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.conductor.phases.progress.gate_inputs import GATE_INPUTS, GateInput
from orchestra.conductor.phases.progress.phase_progress import (
    PhaseFacts,
    execution_readiness,
    phase_facts,
)
from orchestra.score.planning.phase import current_phase_model
from orchestra.tools import Absent, Merged

SLUG = "p1"
BASE = "base"
ITEMS = ("impl-a", "impl-b", f"verify-{SLUG}")
UNAVAILABLE = "unavailable"

Observe = Callable[[PhaseFacts], object]

NON_GATE_FIELDS = frozenset({"phase", "lifecycle", "has_landing"})


def _holds(facts: PhaseFacts) -> bool:
    return bool(facts.acceptances) and all(a.has_run and a.holds for a in facts.acceptances)


def _verified(facts: PhaseFacts) -> bool:
    verify = facts.verify
    return (
        verify is not None
        and verify.review_at_head
        and not verify.gate_missing
        and verify.proof_at_head
    )


OBSERVERS: dict[str, Observe] = {
    "spec": lambda facts: facts.spec.ready,
    "design": lambda facts: facts.design.ready,
    "tasks_review": lambda facts: facts.tasks_review.ready,
    "plan": lambda facts: facts.plan.ready,
    "tasks": lambda facts: execution_readiness(facts.tasks).ready,
    "acceptances": _holds,
    "integration": lambda facts: facts.integration in ("not-required", "passing"),
    "verify": _verified,
    "landing": lambda facts: facts.landing == "landed",
    "branch": lambda facts: isinstance(facts.branch, Merged | Absent),
    "gates": lambda facts: tuple(gate.subject for gate in facts.gates),
    "prerequisites": lambda facts: tuple(
        (item.subject, item.lifecycle_state) for item in facts.prerequisites
    ),
}


def declared_types(fact: str, table: Mapping[str, GateInput]) -> frozenset[str]:
    return table[fact].record_types


def _landing_body(repo: Path) -> str:
    return BODY + f"## Landing\n\n- Repo: `{repo}`\n"


def _check_run(project: Project, subject: str, criterion: str, head: str, **extra: object) -> None:
    create(
        project,
        "tuner:check-run",
        subject,
        {
            "criterion_id": criterion,
            "result": "pass",
            "revision": head,
            "method": "check",
            "runner": "orchestra",
            "signed_by": "",
            "effort": EFFORT,
            **extra,
        },
    )


def _ready_store(tmp_path: Path) -> tuple[Project, Path]:
    repo = make_git_repo()
    git(repo, "branch", "-M", "main")
    git(repo, "branch", f"phase/{SLUG}")
    worktree = repo / ".worktrees" / SLUG
    added = git(repo, "worktree", "add", "-q", str(worktree), f"phase/{SLUG}")
    assert added.returncode == 0, added.stderr
    head = git(worktree, "rev-parse", "HEAD").stdout.strip()
    project = _project(tmp_path)
    write_policy(project.project_root, mode="smoke", command="true", gate="required")
    create(
        project,
        "score:phase",
        BASE,
        {"title": BASE, "ordinal": 1, "effort": EFFORT, "weight": "light"},
        BODY,
    )
    create(
        project,
        "score:phase",
        SLUG,
        {
            "title": SLUG,
            "ordinal": 2,
            "effort": EFFORT,
            "weight": "light",
            "depends_on": [BASE],
        },
        _landing_body(repo),
    )
    for item in ITEMS:
        depends = list(ITEMS[:2]) if item == ITEMS[2] else []
        create(
            project,
            "score:work-item",
            item,
            {
                "title": item,
                "phase": SLUG,
                "kind": "deliver",
                "assignee": "",
                "effort": EFFORT,
                "requirements": ["R1"],
                "depends_on": depends,
            },
            "## Description\nImplement R1.",
        )
    create(
        project,
        "score:acceptance",
        f"{SLUG}-ac",
        {
            "method": "check",
            "phase": SLUG,
            "effort": EFFORT,
            "verify_command": "true",
            "requirement": "R1",
        },
    )
    for step in ("spec", "design", "tasks"):
        _review(project, SLUG, step)
    for item in ITEMS:
        record = project.resolve("score:work-item", item)
        project.update(record["id"], record_type="score:work-item", transition="in_progress")
        project.update(record["id"], record_type="score:work-item", transition="done")
        create(
            project,
            "conductor:execution-report",
            item,
            {
                "work_item": item,
                "result": "pass",
                "verdict": "pass",
                "revision": head,
                "effort": EFFORT,
            },
        )
    acceptance = project.resolve("score:acceptance", f"{SLUG}-ac")
    _check_run(project, acceptance["subject"], acceptance["id"], head)
    _check_run(
        project,
        f"{SLUG}-review",
        f"{SLUG}-review",
        head,
        method="review",
        runner="",
        evidence_kind="review",
    )
    _check_run(
        project,
        f"{SLUG}-suite",
        f"{SLUG}-suite",
        head,
        evidence_kind="integration",
    )
    create(
        project,
        "conductor:integration-report",
        f"{SLUG}-integration",
        {"phase": SLUG, "effort": EFFORT, "result": "pass", "revision": head},
        "## Interfaces\nReviewed.\n## Assumptions\nReviewed.\n"
        "## Invariants\nReviewed.\n## Conflicts\nNone.",
    )
    create(
        project,
        "conductor:proof-packet",
        SLUG,
        {"phase": SLUG, "effort": EFFORT, "revision": head, "base": "main", "kind": "claims"},
        "## Look\nl\n\n## Machine\nm\n\n## Attention\nnone\n\n## Diff\n1 file changed\n",
    )
    create(
        project,
        "conductor:landing",
        SLUG,
        {
            "phase": SLUG,
            "effort": EFFORT,
            "number": 7,
            "url": "https://github.com/o/r/pull/7",
            "head_sha": head,
            "result": "success",
        },
    )
    return project, repo


def _gated(project: Project) -> list[Record]:
    create(
        project,
        "tuner:finding",
        "needs-a-human",
        {
            "claim": "spec-gap on p1",
            "basis": "observed",
            "invalidated_when": "human clears",
            "effort": EFFORT,
            "needs": "human",
        },
        "## Evidence\n\ne\n\n## Consequence\n\nc\n\n## Follow-up\n\nf",
    )
    return project.records()


def _observe(project: Project, records: list[Record], observe: Observe) -> object:
    phase = current_phase_model(SLUG, records)
    if phase is None:
        return UNAVAILABLE
    try:
        return observe(phase_facts(project, records, phase))
    except (LookupError, ValueError):
        return UNAVAILABLE


def _without(records: list[Record], record_type: str) -> list[Record]:
    return [record for record in records if record["record_type"] != record_type]


@pytest.mark.parametrize("fact", sorted(OBSERVERS))
def test_declared_inputs_knock_out(tmp_path: Path, fact: str) -> None:
    project, _repo = _ready_store(tmp_path)
    records = _gated(project) if fact == "gates" else project.records()
    observe = OBSERVERS[fact]
    baseline = _observe(project, records, observe)
    assert baseline not in (False, (), UNAVAILABLE), f"{fact} is not ready in the seeded store"
    declared = declared_types(fact, GATE_INPUTS)
    present = {record["record_type"] for record in records}

    assert declared <= present, f"{fact} declares types absent from the store"
    for record_type in sorted(present):
        outcome = _observe(project, _without(records, record_type), observe)
        if record_type in declared:
            assert outcome != baseline, f"{fact} stays ready without declared {record_type}"
        else:
            assert outcome == baseline, f"{fact} changes without undeclared {record_type}"


def test_observers_gate_inputs_and_phase_facts_agree() -> None:
    gate_fields = {f.name for f in dataclasses.fields(PhaseFacts)} - NON_GATE_FIELDS

    assert set(OBSERVERS) == set(GATE_INPUTS)
    assert set(OBSERVERS) == gate_fields
    assert set(GATE_INPUTS) == gate_fields


def test_missing_gate_input_key_is_an_error() -> None:
    with pytest.raises(KeyError):
        declared_types("not-a-gate-fact", GATE_INPUTS)
