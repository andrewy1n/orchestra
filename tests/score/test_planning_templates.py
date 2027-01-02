"""The planning templates, briefs, checker, and Score schemas agree."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from canon_support import create, make_project
from conftest import REPO_ROOT

from orchestra.canon.project import Project
from orchestra.canon.sections import body_sections, body_subsections
from orchestra.cli import main
from orchestra.conductor.briefs import render as skill_briefs
from orchestra.conductor.briefs.render import Section, render_skill_brief
from orchestra.conductor.phases.progress.blueprint_check import (
    BLUEPRINT_SECTIONS,
    _template_problems,
    blueprint_problems,
)
from orchestra.score.planning.blueprint import compute_contract_sha256, contract_requirements
from orchestra.score.planning.templates import (
    ARCHITECTURE_SECTION,
    BLUEPRINT,
    MILESTONE,
    MILESTONE_GOAL,
    PHASE_ARTIFACT,
    PHASE_OUTLINE,
    WORK_ITEM,
    blueprint_at,
    blueprint_brief,
    blueprint_scaffold,
    childless_sections,
    latest_template_version,
    parent_sections,
    schema_section_names,
)

PACKAGED = REPO_ROOT / "orchestra" / "score" / "schemas" / "score.json"
TRACKED = REPO_ROOT / ".canon" / "schemas" / "score.json"
TEMPLATE_FILE = (
    REPO_ROOT / "orchestra" / "conductor" / "briefs" / "sections" / "blueprint-template.md"
)
RECORD_TEMPLATES = {
    "milestone": MILESTONE,
    "phase": PHASE_OUTLINE,
    "blueprint": BLUEPRINT,
    "work-item": WORK_ITEM,
}


def _schema(path: Path) -> dict[str, object]:
    loaded: object = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _sections(document: dict[str, object], name: str) -> list[str]:
    types = document["types"]
    assert isinstance(types, dict)
    record = types[name]
    assert isinstance(record, dict)
    sections = record["sections"]
    assert isinstance(sections, list)
    assert all(isinstance(section, str) for section in sections)
    return sections


def test_packaged_and_tracked_schemas_match_the_template() -> None:
    assert PACKAGED.read_text(encoding="utf-8") == TRACKED.read_text(encoding="utf-8")
    packaged = _schema(PACKAGED)
    for name, template in RECORD_TEMPLATES.items():
        assert _sections(packaged, name) == list(schema_section_names(template))


def test_blueprint_versions_have_distinct_heading_trees() -> None:
    assert blueprint_at(1) is BLUEPRINT
    assert parent_sections(BLUEPRINT)["Implementation Plan"] == (
        "Touchpoints",
        "Local decisions",
        "Risks and open questions",
    )
    assert latest_template_version() == 4
    assert parent_sections(blueprint_at(2)) == {
        "Contract": ("Requirements", "Proof intent", "Non-goals"),
        "Implementation Plan": (
            "Touchpoints",
            "Dependents",
            "Local decisions",
            "Risks",
            "Open questions",
        ),
    }
    assert parent_sections(blueprint_at(3)) == {
        "Contract": ("Requirements", "Proof intent", "Demonstrations", "Non-goals"),
        "Implementation Plan": (
            "Touchpoints",
            "Dependents",
            "Local decisions",
            "Risks",
            "Open questions",
        ),
    }
    assert (
        parent_sections(blueprint_at(4))
        == BLUEPRINT_SECTIONS
        == {
            "Contract": (
                "Requirements",
                "Proof intent",
                "Demonstrations",
                "States and failures",
                "Non-goals",
            ),
            "Implementation Plan": (
                "Touchpoints",
                "Dependents",
                "Local decisions",
                "Risks",
                "Open questions",
            ),
        }
    )
    for version in (1, 2, 3, 4):
        assert childless_sections(blueprint_at(version)) == (ARCHITECTURE_SECTION,)
        assert schema_section_names(blueprint_at(version)) == schema_section_names(BLUEPRINT)


def test_blueprint_template_is_generated_without_a_packaged_duplicate() -> None:
    assert not TEMPLATE_FILE.exists()
    assert skill_briefs.read_section("blueprint-template") == blueprint_brief()


def test_skill_brief_generates_blueprint_with_custom_section_source(tmp_path: Path) -> None:
    (tmp_path / "custom.md").write_text("Custom context.", encoding="utf-8")
    (tmp_path / "blueprint-template.md").write_text("Stale blueprint.", encoding="utf-8")
    sections = (Section("custom"), Section("blueprint-template"))
    assert render_skill_brief("close", {"close": sections}, tmp_path) == (
        f"Custom context.\n\n{blueprint_brief().strip()}"
    )


def test_blueprint_template_section_ignores_the_packaged_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _Packaged:
        def joinpath(self, _name: str) -> _Packaged:
            return self

        def read_text(self, *, encoding: str) -> str:
            del encoding
            return "stale packaged section"

    monkeypatch.setattr(skill_briefs.resources, "files", lambda _package: _Packaged())
    assert skill_briefs.read_section("blueprint-template") == blueprint_brief()


def test_the_plan_brief_shows_the_requires_format() -> None:
    brief = render_skill_brief("plan")

    assert "# Phase outline" in brief
    assert "## Requires\n\n- `<phase-slug>`: <exact Provides entry" in brief


def test_init_and_align_briefs_render_the_outline_and_artifact() -> None:
    init = render_skill_brief("init")
    align = render_skill_brief("align")
    for brief in (init, align):
        assert f"## {MILESTONE_GOAL}" in brief
        for heading in ("Settled decisions", "Non-goals", "Phases"):
            assert f"## {heading}" in brief
        assert f"- {chr(96)}<phase-slug>{chr(96)}: <exact Provides entry" in brief
        for heading in PHASE_OUTLINE.headings:
            assert f"## {heading.name}" in brief
    assert "Phase `## Outcome`" in init
    for heading in PHASE_ARTIFACT.headings:
        assert f"## {heading.name}" in align
    assert "orchestra artifact publish" in align
    assert "score:artifact" in align


def test_plan_brief_renders_the_blueprint_and_work_item_trees() -> None:
    brief = render_skill_brief("plan")
    for template in (blueprint_at(4), WORK_ITEM):
        for heading in template.headings:
            assert f"## {heading.name}" in brief
            for child in heading.children:
                assert f"### {child.name}" in brief
    assert "`template_version` to the latest supported version (4)" in brief
    assert f"```markdown\n{blueprint_scaffold()}```" in brief
    assert "orchestra plan scaffold" in brief
    assert "orchestra artifact publish" in brief
    assert "orchestra artifact export --id <revision-id>" in brief
    assert "`[verification] test_paths`" in brief
    assert "default `tests/**/*.py`" in brief
    assert "a check ID from `[checks]`" in brief
    assert "program a configured check uses" in brief


def test_version_2_scaffold_has_the_template_shape_and_only_content_problems(
    tmp_path: Path,
) -> None:
    requires = "The earlier phase shipped the store."
    body = blueprint_scaffold(requires=requires)
    assert "template_version" not in body
    sections = body_sections(body)
    listed = body_subsections(sections["Contract"])["Requirements"]
    assert contract_requirements(listed) == [("R1", "<requirement>")]
    assert listed.splitlines()[1:] == [
        "  - Pre: <precondition, or none>",
        "  - Post: <postcondition>",
        "  - On-violation: <failure behavior, or none>",
    ]
    proof = body_subsections(sections["Contract"])["Proof intent"]
    assert [line.split(":")[0] for line in proof.splitlines()[1:]] == [
        "  - Post",
        "  - On-violation",
    ]
    assert proof.count("test file matching [verification] test_paths") == 2
    assert proof.count("check ID from [checks]") == 2
    assert proof.count("command whose program a check uses") == 2
    assert "Demonstrations" in body_subsections(sections["Contract"])
    plan = body_subsections(sections["Implementation Plan"])
    assert plan["Touchpoints"].splitlines() == ["- edit `<existing path>`", "- new `<new path>`"]
    assert plan["Open questions"] == "none"
    assert requires in sections["Implementation Plan"]
    assert "Local decisions" in body

    project = make_project(tmp_path / "repo")
    create(project, "score:effort", "ef", {"goal": "Ship", "kind": "deliver"})
    create(
        project,
        "score:phase",
        "ph",
        {"title": "Phase", "ordinal": 1, "effort": "ef"},
        "## Problem\n\np\n\n## Approach\n\na\n\n## Exit criteria\n\ne\n",
    )
    create(
        project,
        "score:blueprint",
        "ph",
        {
            "phase": "ph",
            "effort": "ef",
            "domain": "general",
            "requirements": ["R1"],
            "template_version": 4,
            "contract_sha256": compute_contract_sha256(sections["Contract"]),
        },
        body,
    )
    create(
        project,
        "score:work-item",
        "build",
        {
            "title": "Build",
            "assignee": "agent",
            "effort": "ef",
            "phase": "ph",
            "requirements": ["R1"],
            "depends_on": [],
        },
        "## Description\n\nBuild it.\n\n## Approach\n\nWrite it.\n",
    )

    problems = blueprint_problems(project.records(), "ph", project.project_root)
    assert _template_problems(body, 4) == []
    content = (
        "Proof intent",
        "touchpoint",
        "### Dependents",
        "touches",
        "### Demonstrations",
        "### States and failures",
    )
    assert [problem for problem in problems if not any(word in problem for word in content)] == [
        problem for problem in problems if problem.startswith("blueprint: cannot read repository")
    ]


def _run_scaffold(project: Project, phase: str) -> int:
    root = str(project.project_root)
    return main(["plan", "scaffold", phase, "--cwd", root, "--store", root])


def _phase_body(requires: str | None) -> str:
    middle = "" if requires is None else f"## Requires\n\n{requires}\n\n"
    return f"## Problem\n\np\n\n{middle}## Approach\n\na\n\n## Exit criteria\n\ne\n"


def test_scaffold_command_copies_current_requires_and_passes_the_section_check(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = make_project(tmp_path / "repo")
    create(project, "score:effort", "ef", {"goal": "Ship", "kind": "deliver"})
    old = create(
        project,
        "score:phase",
        "ph",
        {"title": "Phase", "ordinal": 1, "effort": "ef"},
        _phase_body("Superseded requirement."),
    )
    project.supersede(
        old["id"], body=_phase_body("Copied phase context."), expected_revision=old["revision"]
    )

    code = _run_scaffold(project, "ph")
    captured = capsys.readouterr()

    assert code == 0, captured.err
    assert captured.out == blueprint_scaffold(requires="Copied phase context.")
    assert "Superseded requirement." not in captured.out
    assert _template_problems(captured.out, 4) == []
    sections = body_sections(captured.out)
    for heading in blueprint_at(4).headings:
        assert heading.name in sections
        assert set(body_subsections(sections[heading.name])) == {
            child.name for child in heading.children
        }
    assert ARCHITECTURE_SECTION in sections
    local = body_subsections(sections["Implementation Plan"])["Local decisions"]
    assert "Copied phase context." in local


@pytest.mark.parametrize("requires", [None, ""])
def test_scaffold_command_keeps_the_placeholder_without_requires(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], requires: str | None
) -> None:
    project = make_project(tmp_path / "repo")
    create(project, "score:effort", "ef", {"goal": "Ship", "kind": "deliver"})
    create(
        project,
        "score:phase",
        "ph",
        {"title": "Phase", "ordinal": 1, "effort": "ef"},
        _phase_body(requires),
    )

    code = _run_scaffold(project, "ph")
    captured = capsys.readouterr()

    assert code == 0, captured.err
    assert captured.out == blueprint_scaffold()
    assert _template_problems(captured.out, 4) == []


def test_scaffold_command_names_a_missing_phase(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = make_project(tmp_path / "repo")

    code = _run_scaffold(project, "missing")

    assert code == 2
    assert "no score:phase with subject 'missing'" in capsys.readouterr().err


def test_scaffold_refuses_unsupported_active_version(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = make_project(tmp_path / "repo")
    create(project, "score:effort", "ef", {"goal": "Ship", "kind": "deliver"})
    create(
        project,
        "score:phase",
        "ph",
        {"title": "Phase", "ordinal": 1, "effort": "ef"},
        _phase_body(None),
    )
    body = blueprint_scaffold()
    project.create(
        record_type="score:blueprint",
        subject="ph",
        payload={
            "phase": "ph",
            "effort": "ef",
            "domain": "general",
            "requirements": ["R1"],
            "template_version": 999,
            "contract_sha256": compute_contract_sha256(body_sections(body)["Contract"]),
        },
        body=body,
    )
    assert _run_scaffold(project, "ph") == 2
    assert "active blueprint template_version is missing or unknown" in capsys.readouterr().err


def test_scaffold_rejects_unknown_template_version() -> None:
    with pytest.raises(ValueError, match="unknown template version 999"):
        blueprint_scaffold(version=999)


def test_first_plan_and_requested_full_replan_use_latest_template(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = make_project(tmp_path / "repo")
    create(project, "score:effort", "ef", {"goal": "Ship", "kind": "deliver"})
    create(
        project,
        "score:phase",
        "ph",
        {"title": "Phase", "ordinal": 1, "effort": "ef"},
        _phase_body(None),
    )
    assert _run_scaffold(project, "ph") == 0
    assert capsys.readouterr().out == blueprint_scaffold(version=4)

    body = blueprint_scaffold(version=1)
    first = project.create(
        record_type="score:blueprint",
        subject="ph",
        payload={
            "phase": "ph",
            "effort": "ef",
            "domain": "general",
            "requirements": ["R1"],
            "template_version": 1,
            "contract_sha256": compute_contract_sha256(body_sections(body)["Contract"]),
        },
        body=body,
    )
    assert _run_scaffold(project, "ph") == 0
    assert capsys.readouterr().out == body
    replan = project.supersede(
        first["id"], body=body.replace("<path>", "src/main.py"), expected_revision=first["revision"]
    )["record"]
    assert replan["payload"]["template_version"] == 1

    root = str(project.project_root)
    assert main(["plan", "scaffold", "ph", "--full-replan", "--cwd", root, "--store", root]) == 0
    assert capsys.readouterr().out == blueprint_scaffold(version=4)
