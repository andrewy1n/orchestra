from __future__ import annotations

from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort

from orchestra.canon.project import Project
from orchestra.canon.sections import body_sections
from orchestra.canon.types import JsonObject, JsonValue
from orchestra.conductor.phases.progress.blueprint_check import blueprint_problems
from orchestra.score.planning.blueprint import compute_contract_sha256
from orchestra.score.planning.templates import blueprint_scaffold
from tests.interfaces.interfaces_support import Result, invoke

EFFORT = "effort"
PHASE = "phase"
BODY = """## Contract

### Requirements

- **R1:** The module returns one.
- **R2:** The module returns two.

### Proof intent

- R1: a unit test.

### Non-goals

- none

## Implementation Plan

### Touchpoints

- module.py

### Local decisions

- none

### Risks and open questions

- none

## Architecture Updates

none
"""
ITEM_BODY = "## Description\n\nBuild it.\n\n## Approach\n\nWrite it.\n"


@pytest.fixture
def project(tmp_path: Path) -> Project:
    built = make_project(tmp_path / "repo")
    seed_effort(built, EFFORT, PHASE)
    return built


def _blueprint(
    project: Project,
    body: str = BODY,
    digest: str | None = None,
    version: int | None = 1,
    requirements: tuple[str, ...] = ("R1", "R2"),
) -> None:
    contract = body_sections(body)["Contract"]
    payload: JsonObject = {
        "phase": PHASE,
        "effort": EFFORT,
        "domain": "general",
        "requirements": list(requirements),
        "protected_paths": [],
        "contract_sha256": digest or compute_contract_sha256(contract),
    }
    if version is not None:
        payload["template_version"] = version
    create(project, "score:blueprint", PHASE, payload, body)


def _item(
    project: Project,
    subject: str = "build",
    body: str = ITEM_BODY,
    drop: str | None = None,
    requirements: tuple[str, ...] = ("R1", "R2"),
) -> None:
    payload: JsonObject = {
        "title": "Build",
        "assignee": "agent",
        "effort": EFFORT,
        "phase": PHASE,
        "requirements": list(requirements),
        "depends_on": [],
    }
    if drop is not None:
        del payload[drop]
    create(project, "score:work-item", subject, payload, body)


def _problems(project: Project) -> tuple[str, ...]:
    return blueprint_problems(project.records(), PHASE, project.project_root)


def _check(project: Project) -> Result:
    root = project.project_root
    return invoke("orchestra", ["blueprint", "check", "--phase", PHASE, "--store", str(root)], root)


def test_a_plan_that_follows_the_template_has_no_problem(project: Project) -> None:
    _blueprint(project)
    _item(project)

    assert _problems(project) == ()


def test_frozen_runner_pools_version_1_body_passes(project: Project) -> None:
    fixture = Path(__file__).with_name("fixtures") / "runner-pools-v1.md"
    requirements = tuple(f"R{number}" for number in range(1, 12))
    _blueprint(project, fixture.read_text(encoding="utf-8"), version=1, requirements=requirements)
    _item(project, requirements=requirements)

    assert _problems(project) == ()


def test_version_2_blueprint_without_dependents_names_the_heading(project: Project) -> None:
    body = blueprint_scaffold(version=2).replace("### Dependents\n", "")
    _blueprint(project, body, version=2, requirements=("R1",))
    _item(project, requirements=("R1",))

    assert _problems(project) == (
        "blueprint: missing section ### Dependents under ## Implementation Plan",
    )


def test_a_phase_without_a_blueprint_is_named(project: Project) -> None:
    assert _problems(project) == ("blueprint: no active score:blueprint for phase 'phase'",)


@pytest.mark.parametrize(
    ("heading", "parent"),
    [
        ("Requirements", "Contract"),
        ("Proof intent", "Contract"),
        ("Non-goals", "Contract"),
        ("Touchpoints", "Implementation Plan"),
        ("Local decisions", "Implementation Plan"),
        ("Risks and open questions", "Implementation Plan"),
    ],
)
def test_each_missing_subsection_is_named(project: Project, heading: str, parent: str) -> None:
    _blueprint(project, BODY.replace(f"### {heading}\n", ""))
    _item(project)

    assert f"blueprint: missing section ### {heading} under ## {parent}" in _problems(project)


def test_an_empty_subsection_is_named(project: Project) -> None:
    _blueprint(project, BODY.replace("- module.py\n", ""))
    _item(project)

    assert _problems(project) == (
        "blueprint: missing section ### Touchpoints under ## Implementation Plan",
    )


@pytest.mark.parametrize("replacement", ["", "## Architecture Updates\n"], ids=["omitted", "empty"])
def test_a_missing_architecture_section_is_named(project: Project, replacement: str) -> None:
    _blueprint(project, BODY.replace("## Architecture Updates\n\nnone\n", replacement))
    _item(project)

    assert _problems(project) == ("blueprint: missing section ## Architecture Updates",)


def test_a_nested_architecture_section_is_refused(project: Project) -> None:
    _blueprint(project, BODY.replace("## Architecture Updates", "### Architecture Updates"))
    _item(project)

    assert _problems(project) == (
        "blueprint: ### Architecture Updates must be a ## section, "
        "not part of ## Implementation Plan",
        "blueprint: missing section ## Architecture Updates",
    )


def test_malformed_architecture_updates_are_refused(project: Project) -> None:
    _blueprint(
        project, BODY.replace("## Architecture Updates\n\nnone", "## Architecture Updates\n\n{")
    )
    _item(project)

    refused = _check(project)

    assert refused.code == 1
    assert "architecture updates are not valid JSON" in refused.err


def test_a_stale_contract_hash_is_named(project: Project) -> None:
    _blueprint(project, digest="sha256:" + "0" * 64)
    _item(project)

    refused = _check(project)

    assert refused.code == 1
    assert "contract_sha256 mismatch" in refused.err


def test_the_command_passes_a_plan_and_writes_no_record(project: Project) -> None:
    _blueprint(project)
    _item(project)
    before = [record["revision"] for record in project.records()]

    passed = _check(project)

    assert passed.code == 0, passed.err
    assert passed.out == "phase: blueprint check passes\n"
    assert [record["revision"] for record in project.records()] == before


def test_a_phase_without_work_items_is_named(project: Project) -> None:
    _blueprint(project)

    assert _problems(project) == ("work items: the phase has none",)


def test_a_missing_work_item_approach_is_named(project: Project) -> None:
    _blueprint(project)
    _item(project, body=ITEM_BODY.replace("## Approach", "## Notes"))

    assert _problems(project) == ("work item build: missing section ## Approach",)


def test_a_missing_depends_on_is_named(project: Project) -> None:
    _blueprint(project)
    _item(project, drop="depends_on")

    assert _problems(project) == ("work item build: missing field depends_on",)


def test_missing_requirements_are_named(project: Project) -> None:
    _blueprint(project)
    _item(project, drop="requirements")

    assert _problems(project) == (
        "work item build: missing field requirements",
        "work items: no work item carries R1",
        "work items: no work item carries R2",
    )


def test_an_unknown_and_an_uncarried_requirement_are_named(project: Project) -> None:
    _blueprint(project)
    _item(project, requirements=("R1", "R9"))

    assert _problems(project) == (
        "work item build: unknown requirement R9",
        "work items: no work item carries R2",
    )


@pytest.mark.parametrize("version", [None, 9, "1", True, 1.0, []])
def test_a_missing_or_unknown_template_version_is_refused(
    project: Project, version: JsonValue
) -> None:
    _blueprint(project)
    _item(project)
    records = project.records()
    blueprint = next(record for record in records if record["record_type"] == "score:blueprint")
    if version is None:
        del blueprint["payload"]["template_version"]
    else:
        blueprint["payload"]["template_version"] = version

    assert blueprint_problems(records, PHASE, project.project_root) == (
        "blueprint: template_version is missing or unknown",
    )


@pytest.mark.parametrize("subject", ["fix-build", "verify-build"])
def test_repair_and_verify_items_are_refused(project: Project, subject: str) -> None:
    _blueprint(project)
    _item(project, subject=subject)

    assert _problems(project) == (
        f"work item {subject}: fix-* and verify-* work items are not allowed",
    )
