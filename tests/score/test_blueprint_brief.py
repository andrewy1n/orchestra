from __future__ import annotations

import base64
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
from canon_support import REPO, create, make_project

from orchestra.canon.content import content_digest
from orchestra.canon.errors import RecordShapeError
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.conductor.briefs.render import render_skill_brief
from orchestra.score.planning.artifacts import ArtifactError, compute_blueprint_contract_sha256
from orchestra.score.planning.blueprint import (
    BLUEPRINT_TYPE,
    compute_contract_sha256,
    filter_contract_for_requirements,
)
from orchestra.views.render import ViewError, render_brief

SUBJECT = "style-tokens"
PHASE = "p1"
ARTIFACT = ".orchestra/artifacts/p1/tokens.css"
TOKEN_CSS = ":root { --brief-accent: #336699; }\n"
PREFIX_ID = "constraint-prefix-rule"
PINNED_ID = "constraint-pinned-rule"
DESCRIPTION = "Inject the pinned stylesheet into the brief."
APPROACH = "Read the artifact from the worktree and quote the locked lines."
CONTRACT = "\n".join(
    [
        "### Requirements",
        "",
        "- **R1:** quote the first proof",
        "  nested detail",
        "",
        "- **R2:** unrelated second proof",
        "  drop detail",
        "",
        "- **R3:** quote the third proof",
        "",
        "### Non-goals",
        "",
        "- no extra scope",
        "",
        "### Invariants",
        "",
        "- records stay valid",
        "",
        "### Domain Addendum",
        "",
        "Stay in the views package.",
    ]
)
PLAN = "\n".join(
    [
        "```mermaid",
        "flowchart TD",
        "  StyleTokens --> Brief",
        "```",
        "",
        "### Touchpoint & Guard Map",
        "",
        "- orchestra/views/render.py guards the brief.",
        "",
        "### Local Decisions",
        "",
        "- Keep the legacy brief when no blueprint is active.",
    ]
)


def _json_list(values: list[str]) -> list[JsonValue]:
    items: list[JsonValue] = []
    for value in values:
        items.append(value)
    return items


def _record(
    record_type: str,
    subject: str,
    payload: JsonObject,
    body: str = "",
    *,
    record_id: str | None = None,
    state: str = "active",
) -> Record:
    return {
        "id": record_id or f"id-{record_type}-{subject}",
        "record_type": record_type,
        "subject": subject,
        "payload": payload,
        "lifecycle_state": state,
        "relationships": {},
        "revision": "rev",
        "recorded_at": "2026-01-01T00:00:00Z",
        "body": body,
    }


def _legacy_work_item() -> Record:
    payload: JsonObject = {
        "title": "Build it",
        "phase": PHASE,
        "kind": "deliver",
        "effort": "alpha",
        "assignee": "agent-1",
    }
    body = "## Description\n\nBuild the thing.\n\n## Approach\n\nKeep the old brief.\n"
    return _record("score:work-item", "build-it", payload, body, state="in_progress")


def _blueprint(
    *,
    phase: str = PHASE,
    state: str = "active",
    artifacts: list[str] | None = None,
    pins: list[str] | None = None,
    root: Path | None = None,
) -> Record:
    artifact_paths = [ARTIFACT] if artifacts is None else artifacts
    constraint_ids = [PREFIX_ID, PINNED_ID] if pins is None else pins
    if root is None:
        digest = compute_contract_sha256(CONTRACT)
    else:
        digest = compute_blueprint_contract_sha256(root, CONTRACT, artifact_paths)
    payload: JsonObject = {
        "phase": phase,
        "effort": "alpha",
        "domain": "ui",
        "requirements": _json_list(["R1", "R2", "R3"]),
        "artifacts": _json_list(artifact_paths),
        "standing_constraints": _json_list(constraint_ids),
        "contract_sha256": digest,
    }
    body = f"## Contract\n\n{CONTRACT}\n\n## Implementation Plan\n\n{PLAN}\n"
    return _record(
        BLUEPRINT_TYPE,
        "p1-blueprint",
        payload,
        body,
        record_id="blueprint-p1",
        state=state,
    )


def _work_item(
    *,
    subject: str = SUBJECT,
    touches: list[str] | None = None,
    requirements: list[str] | None = None,
) -> Record:
    touch_paths = ["orchestra/views/render.py"] if touches is None else touches
    requirement_ids = ["R1", "R3"] if requirements is None else requirements
    payload: JsonObject = {
        "title": "Style tokens",
        "phase": PHASE,
        "kind": "deliver",
        "effort": "alpha",
        "assignee": "agent-1",
        "write_root": "/tmp/wt-style",
        "requirements": _json_list(requirement_ids),
        "touches": _json_list(touch_paths),
        "depends_on": _json_list(["seed-store"]),
    }
    body = f"## Description\n\n{DESCRIPTION}\n\n## Approach\n\n{APPROACH}\n"
    return _record(
        "score:work-item",
        subject,
        payload,
        body,
        record_id=f"work-{subject}",
        state="in_progress",
    )


def _architecture() -> list[Record]:
    return [
        _record(
            "composer:component",
            "views",
            {"area": "interfaces", "module_prefixes": _json_list(["orchestra.views"])},
            "## Responsibility\n\nRender derived views.\n",
            record_id="component-views",
        ),
        _record(
            "composer:component",
            "score-core",
            {"area": "score", "module_prefixes": _json_list(["orchestra.score"])},
            "## Responsibility\n\nPlan the work.\n",
            record_id="component-score-core",
        ),
        _record(
            "composer:interface",
            "read-api",
            {"connects": _json_list(["views"])},
            "## Provides\n\nTyped reads for briefs.\n",
            record_id="interface-read-api",
        ),
        _record(
            "composer:interface",
            "plan-api",
            {"connects": _json_list(["score-core"])},
            "## Provides\n\nPlanning calls.\n",
            record_id="interface-plan-api",
        ),
        _record(
            "composer:architecture-decision",
            "Typed boundaries",
            {"status": "accepted", "affects": _json_list(["views"])},
            "## Rationale\n\nShape the brief from records.\n",
            record_id="decision-typed-boundaries",
        ),
        _record(
            "composer:architecture-decision",
            "Score stays separate",
            {"status": "accepted", "affects": _json_list(["score-core"])},
            "## Rationale\n\nPlanning is not a view.\n",
            record_id="decision-score-separate",
        ),
        _record(
            "score:standing-constraint",
            "prefix-rule",
            {
                "area": "interfaces",
                "rule": "Keep prefixes honest.",
                "check": "pytest tests/views",
                "targets": _json_list(["views"]),
            },
            "## Basis\n\nPrefix basis.\n",
            record_id=PREFIX_ID,
        ),
        _record(
            "score:standing-constraint",
            "pinned-rule",
            {
                "area": "general",
                "rule": "Follow the pinned rule.",
                "check": "ruff",
                "targets": _json_list(["score-core"]),
            },
            "## Basis\n\nPinned from the blueprint.\n",
            record_id=PINNED_ID,
        ),
    ]


def _records(
    *,
    artifacts: list[str] | None = None,
    pins: list[str] | None = None,
    touches: list[str] | None = None,
    blueprint_state: str = "active",
    blueprint_phase: str = PHASE,
    include_blueprint: bool = True,
    root: Path | None = None,
) -> list[Record]:
    records = [_work_item(touches=touches), *_architecture()]
    if include_blueprint:
        records.append(
            _blueprint(
                phase=blueprint_phase,
                state=blueprint_state,
                artifacts=artifacts,
                pins=pins,
                root=root,
            )
        )
    return records


def _section(text: str, heading: str) -> str:
    marker = f"## {heading}"
    start = text.index(marker)
    rest = text[start + len(marker) :]
    next_heading = rest.find("\n## ")
    if next_heading == -1:
        return rest
    return rest[:next_heading]


def _write_artifact(root: Path) -> None:
    path = root / ARTIFACT
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(TOKEN_CSS, encoding="utf-8")


def test_plan_brief_explains_version_2_rules_and_skill_uses_version_2() -> None:
    brief = render_skill_brief("plan")
    assert "nest `Pre`, `Post` and `On-violation` under each requirement ID" in brief
    assert "nest `Post` and `On-violation` proof lines under the matching ID" in brief
    assert "use `edit` for an existing path and `new` for a new path" in brief
    assert "`### Dependents`, name the paths and guards" in brief
    assert "put `none` in `### Open questions`" in brief
    assert "paths it will change in `touches`" in brief
    assert "When two items have overlapping paths, order them with `depends_on`" in brief
    assert "Version 3 requires `### Demonstrations` inside `## Contract`" in brief
    assert "UI lines need `[review.tour]`" in brief
    assert "Version 4 requires `### States and failures` inside `## Contract`" in brief
    assert "interrupted, cancelled, retried, resumed, stale or invalid state" in brief
    assert "which callers see a new error" in brief
    assert "protected guard list" in brief

    skill = (REPO / "skills/plan/SKILL.md").read_text(encoding="utf-8")
    assert '"template_version":4,' in skill
    assert '"touches":["<repo-relative-path>"]' in skill
    assert "orchestra artifact publish" in skill
    assert "orchestra artifact associate" in skill
    assert "orchestra artifact export --id <revision-id>" in skill
    assert '"artifact_pins":["<revision-id>"]' in skill


def test_blueprint_brief_grounds_scope_contract_plan_architecture_and_checklist(
    tmp_path: Path,
) -> None:
    _write_artifact(tmp_path)
    text = render_brief(SUBJECT, _records(root=tmp_path), root=tmp_path)
    digest = compute_blueprint_contract_sha256(tmp_path, CONTRACT, [ARTIFACT])

    assert text.startswith(f"# Brief: {SUBJECT}\n")
    assert "Derived brief — not authoritative" in text
    assert text.index("## Task Scope") < text.index("## Locked Contract")
    assert text.index("## Locked Contract") < text.index("## Pinned Artifacts")
    assert text.index("## Pinned Artifacts") < text.index("## Implementation Plan")
    assert text.index("## Implementation Plan") < text.index("## Architecture Context")
    assert text.index("## Architecture Context") < text.index("## Done Checklist")

    scope = _section(text, "Task Scope")
    assert "**title**: Style tokens" in scope
    assert "**phase**: p1" in scope
    assert "**effort**: alpha" in scope
    assert "**state**: in_progress" in scope
    assert "**assignee**: agent-1" in scope
    assert "**write_root**: /tmp/wt-style" in scope
    assert "**requirements**: R1, R3" in scope
    assert "**touches**: orchestra/views/render.py" in scope
    assert "**depends_on**: seed-store" in scope
    assert DESCRIPTION in scope
    assert APPROACH in scope

    contract = _section(text, "Locked Contract")
    assert f"**domain**: ui; **contract_sha256**: `{digest}`" in contract
    assert filter_contract_for_requirements(CONTRACT, ["R1", "R3"]) in contract
    assert "quote the first proof" in contract
    assert "nested detail" in contract
    assert "quote the third proof" in contract
    assert "R2" not in contract
    assert "drop detail" not in contract
    assert "- no extra scope" in contract
    assert "- records stay valid" in contract
    assert "Stay in the views package." in contract

    assert TOKEN_CSS in text
    assert f"### `{ARTIFACT}`" in text
    assert "```css" in text
    assert PLAN in text
    assert "```mermaid" in _section(text, "Implementation Plan")
    assert "Touchpoint & Guard Map" in text
    assert "Local Decisions" in text

    architecture = _section(text, "Architecture Context")
    assert (
        "**views** (area: interfaces; prefixes: orchestra.views): Render derived views."
        in architecture
    )
    assert "**read-api** (connects: views): Typed reads for briefs." in architecture
    assert "**Typed boundaries** (accepted): Shape the brief from records." in architecture
    assert "**prefix-rule** (area: interfaces): Keep prefixes honest." in architecture
    assert "Check: pytest tests/views" in architecture
    assert "Basis: Prefix basis." in architecture
    assert text.count("**prefix-rule**") == 1
    assert "**pinned-rule** (area: general): Follow the pinned rule." in architecture
    assert "Check: ruff" in architecture
    assert "Basis: Pinned from the blueprint." in architecture
    assert "score-core" not in text
    assert "plan-api" not in text
    assert "Score stays separate" not in text

    checklist = _section(text, "Done Checklist")
    assert "Write or update tests matching the Locked Contract's proof intent." in checklist
    assert "Run scoped verification checks (tests, typecheck, lint/format)" in checklist
    assert "Commit changes inside the assigned worktree" in checklist
    for heading in ("## Orientation", "## Work Item", "## Acceptance Criteria", "## Findings"):
        assert heading not in text


def test_render_brief_contains_the_version_4_states_section(tmp_path: Path) -> None:
    _write_artifact(tmp_path)
    records = _records(root=tmp_path)
    blueprint = next(record for record in records if record["record_type"] == BLUEPRINT_TYPE)
    contract = f"{CONTRACT}\n\n### States and failures\n\nnone"
    body = blueprint.get("body")
    assert isinstance(body, str)
    blueprint["body"] = body.replace(CONTRACT, contract)
    blueprint["payload"]["template_version"] = 4
    blueprint["payload"]["contract_sha256"] = compute_blueprint_contract_sha256(
        tmp_path, contract, [ARTIFACT]
    )

    text = render_brief(SUBJECT, records, root=tmp_path)

    assert "### States and failures" in text
    assert "none" in _section(text, "Locked Contract")


def test_render_brief_requires_root_to_verify_blueprint(tmp_path: Path) -> None:
    _write_artifact(tmp_path)
    with pytest.raises(
        ArtifactError,
        match="project root is required to verify blueprint contract and load pinned artifacts",
    ):
        render_brief(SUBJECT, _records(root=tmp_path))


def test_render_brief_rejects_edited_pinned_artifact(tmp_path: Path) -> None:
    _write_artifact(tmp_path)
    records = _records(root=tmp_path)
    (tmp_path / ARTIFACT).write_text("changed\n", encoding="utf-8")
    with pytest.raises(ArtifactError, match="contract_sha256 mismatch for phase 'p1'"):
        render_brief(SUBJECT, records, root=tmp_path)


def test_render_brief_rejects_edited_contract_text(tmp_path: Path) -> None:
    _write_artifact(tmp_path)
    records = _records(root=tmp_path)
    blueprint = records[-1]
    body = blueprint.get("body")
    assert isinstance(body, str)
    blueprint["body"] = body.replace("quote the first proof", "quote a changed proof")
    with pytest.raises(ArtifactError, match="contract_sha256 mismatch for phase 'p1'"):
        render_brief(SUBJECT, records, root=tmp_path)


def test_render_brief_rejects_edited_contract_text_without_artifacts(tmp_path: Path) -> None:
    records = _records(artifacts=[], pins=[], touches=[], root=tmp_path)
    blueprint = next(record for record in records if record["record_type"] == BLUEPRINT_TYPE)
    body = blueprint.get("body")
    assert isinstance(body, str)
    blueprint["body"] = body.replace("Stay in the views package.", "Leave the views package.")
    with pytest.raises(ArtifactError, match="contract_sha256 mismatch for phase 'p1'"):
        render_brief(SUBJECT, records, root=tmp_path)


def test_missing_pinned_artifact_fails(tmp_path: Path) -> None:
    with pytest.raises(ArtifactError, match=f"missing pinned artifact: {ARTIFACT}"):
        render_brief(SUBJECT, _records(), root=tmp_path)


def test_missing_pinned_standing_constraint_fails(tmp_path: Path) -> None:
    _write_artifact(tmp_path)
    with pytest.raises(
        ViewError, match="pinned standing constraint 'missing-constraint' was not found"
    ):
        render_brief(SUBJECT, _records(pins=["missing-constraint"], root=tmp_path), root=tmp_path)


def test_blueprint_without_artifacts_or_architecture_omits_those_sections(tmp_path: Path) -> None:
    text = render_brief(
        SUBJECT, _records(artifacts=[], pins=[], touches=[], root=tmp_path), root=tmp_path
    )
    assert "## Pinned Artifacts" not in text
    assert "## Architecture Context" not in text
    assert "## Locked Contract" in text
    assert "## Implementation Plan" in text
    assert "## Done Checklist" in text


def test_work_item_without_a_blueprint_keeps_the_legacy_brief() -> None:
    records = [_legacy_work_item()]
    text = render_brief("build-it", records)
    assert text == render_brief("build-it", records, root=Path("/tmp/unused-brief-root"))
    assert "## Orientation" in text
    assert "## Work Item" in text
    assert "## Acceptance Criteria" in text
    assert "## Locked Contract" not in text
    assert "## Task Scope" not in text
    assert "## Done Checklist" not in text
    assert "Build the thing." in text


def test_blueprint_for_another_phase_keeps_the_legacy_brief() -> None:
    text = render_brief("build-it", [_legacy_work_item(), _blueprint(phase="other")])
    assert "## Orientation" in text
    assert "## Locked Contract" not in text
    assert "Stay in the views package." not in text


def test_superseded_blueprint_keeps_the_legacy_brief() -> None:
    text = render_brief("build-it", [_legacy_work_item(), _blueprint(state="superseded")])
    assert "## Orientation" in text
    assert "## Locked Contract" not in text


def test_unknown_work_item_still_fails_when_a_blueprint_exists() -> None:
    with pytest.raises(ViewError, match="no work item found for subject 'ghost'"):
        render_brief("ghost", _records())


def _run_brief(root: Path, subject: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO)
    env.pop("ORCHESTRA_STORE", None)
    env.pop("CANON_STORE", None)
    return subprocess.run(
        [sys.executable, "-m", "orchestra.cli", "brief", subject],
        capture_output=True,
        text=True,
        cwd=root,
        env=env,
        check=False,
    )


def test_cli_brief_injects_pinned_artifact_and_fails_when_it_is_missing(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    project = make_project(root)
    create(project, "score:effort", "alpha", {"goal": "Style the brief", "kind": "deliver"})
    create(
        project,
        "score:phase",
        PHASE,
        {"title": "Tokens", "ordinal": 1, "effort": "alpha"},
        "## Problem\n\nNeed tokens.\n\n## Approach\n\nPin them.\n\n## Exit criteria\n\nThe brief quotes them.\n",
    )
    constraint = create(
        project,
        "score:standing-constraint",
        "token-rule",
        {
            "area": "interfaces",
            "rule": "Tokens stay pinned.",
            "check": "pytest tests/views",
            "targets": ["views"],
        },
        "## Basis\n\nThe stylesheet is the source of truth.\n",
    )
    pinned = create(
        project,
        "score:standing-constraint",
        "extra-rule",
        {
            "area": "general",
            "rule": "Report the command you ran.",
            "check": "git status",
            "targets": ["score-core"],
        },
        "## Basis\n\nPinned outside the touched prefix.\n",
    )
    create(
        project,
        "composer:component",
        "views",
        {"area": "interfaces", "module_prefixes": ["orchestra.views"]},
        "## Responsibility\n\nRender derived views.\n",
    )
    create(
        project,
        "composer:component",
        "score-core",
        {"area": "score", "module_prefixes": ["orchestra.score"]},
        "## Responsibility\n\nPlan the work.\n",
    )
    create(
        project,
        "composer:interface",
        "read-api",
        {"connects": ["views"]},
        "## Provides\n\nTyped reads for briefs.\n",
    )
    create(
        project,
        "composer:architecture-decision",
        "typed-boundaries",
        {"status": "accepted", "affects": ["views"]},
        "## Rationale\n\nShape the brief from records.\n",
    )
    create(
        project,
        "score:work-item",
        "seed-store",
        {
            "title": "Seed",
            "phase": PHASE,
            "kind": "deliver",
            "assignee": "",
            "effort": "alpha",
        },
        "## Description\n\nSeed the dependency.\n",
    )
    create(
        project,
        "score:work-item",
        SUBJECT,
        {
            "title": "Style tokens",
            "phase": PHASE,
            "kind": "deliver",
            "assignee": "agent-1",
            "effort": "alpha",
            "requirements": ["R1"],
            "touches": ["orchestra/views/render.py"],
            "depends_on": ["seed-store"],
            "write_root": str(root),
        },
        f"## Description\n\n{DESCRIPTION}\n\n## Approach\n\n{APPROACH}\n",
    )
    contract = "\n".join(
        [
            "- **R1:** quote the pinned stylesheet",
            "- **R2:** do not quote this requirement",
            "",
            "### Non-goals",
            "",
            "- no new theme engine",
            "",
            "### Domain Addendum",
            "",
            "UI tokens only.",
        ]
    )
    plan = "\n".join(
        [
            "```mermaid",
            "flowchart TD",
            "  Tokens --> Brief",
            "```",
            "",
            "### Touchpoint & Guard Map",
            "",
            "- Read tokens.css before editing views.",
        ]
    )
    _write_artifact(root)
    blueprint = create(
        project,
        BLUEPRINT_TYPE,
        "p1-blueprint",
        {
            "phase": PHASE,
            "effort": "alpha",
            "domain": "ui",
            "requirements": ["R1", "R2"],
            "artifacts": [ARTIFACT],
            "standing_constraints": [constraint["id"], pinned["id"]],
            "template_version": 1,
            "contract_sha256": compute_blueprint_contract_sha256(root, contract, [ARTIFACT]),
        },
        f"## Contract\n\n{contract}\n\n## Implementation Plan\n\n{plan}\n",
    )

    rendered = _run_brief(root, SUBJECT)
    assert rendered.returncode == 0, rendered.stderr
    assert TOKEN_CSS in rendered.stdout
    assert "quote the pinned stylesheet" in rendered.stdout
    assert "do not quote this requirement" not in rendered.stdout
    assert "no new theme engine" in rendered.stdout
    assert "UI tokens only." in rendered.stdout
    assert "```mermaid" in rendered.stdout
    assert "Touchpoint & Guard Map" in rendered.stdout
    assert "Render derived views." in rendered.stdout
    assert "Typed reads for briefs." in rendered.stdout
    assert "typed-boundaries" in rendered.stdout
    assert "Shape the brief from records." in rendered.stdout
    assert "Tokens stay pinned." in rendered.stdout
    assert "Pinned outside the touched prefix." in rendered.stdout
    assert "**depends_on**: seed-store" in rendered.stdout
    assert "## Done Checklist" in rendered.stdout
    assert "score-core" not in rendered.stdout

    (root / ARTIFACT).write_text(TOKEN_CSS + "/* edited */\n", encoding="utf-8")
    edited_artifact = _run_brief(root, SUBJECT)
    assert edited_artifact.returncode == 1
    assert "contract_sha256 mismatch" in edited_artifact.stderr
    assert edited_artifact.stdout == ""
    _write_artifact(root)

    project.update(
        blueprint["id"],
        record_type=BLUEPRINT_TYPE,
        body=(
            "## Contract\n\n"
            + contract.replace("quote the pinned stylesheet", "quote the edited stylesheet")
            + f"\n\n## Implementation Plan\n\n{plan}\n"
        ),
    )
    edited_contract = _run_brief(root, SUBJECT)
    assert edited_contract.returncode == 1
    assert "contract_sha256 mismatch" in edited_contract.stderr
    assert edited_contract.stdout == ""

    (root / ARTIFACT).unlink()
    missing = _run_brief(root, SUBJECT)
    assert missing.returncode == 1
    assert f"missing pinned artifact: {ARTIFACT}" in missing.stderr
    assert missing.stdout == ""


def test_render_brief_rejects_duplicate_blueprint_requirements(tmp_path: Path) -> None:
    _write_artifact(tmp_path)
    records = _records(root=tmp_path)
    records[-1]["payload"]["requirements"] = ["R1", "R1", "R2", "R3"]
    with pytest.raises(RecordShapeError, match="contains duplicate requirement ids"):
        render_brief(SUBJECT, records, root=tmp_path)


def test_cli_brief_rejects_contract_edits_without_pinned_artifacts(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    project = make_project(root)
    create(project, "score:effort", "alpha", {"goal": "Style the brief", "kind": "deliver"})
    create(
        project,
        "score:phase",
        PHASE,
        {"title": "Tokens", "ordinal": 1, "effort": "alpha"},
        "## Problem\n\nNeed tokens.\n\n## Approach\n\nPin them.\n\n## Exit criteria\n\nThe brief quotes them.\n",
    )
    work = create(
        project,
        "score:work-item",
        SUBJECT,
        {
            "title": "Style tokens",
            "phase": PHASE,
            "kind": "deliver",
            "assignee": "agent-1",
            "effort": "alpha",
            "requirements": ["R1"],
            "touches": [],
            "write_root": str(root),
        },
        f"## Description\n\n{DESCRIPTION}\n\n## Approach\n\n{APPROACH}\n",
    )
    contract = "\n".join(
        [
            "- **R1:** quote the pinned stylesheet",
            "- **R2:** do not quote this requirement",
        ]
    )
    plan = "Ship the tokens."
    blueprint = create(
        project,
        BLUEPRINT_TYPE,
        "p1-blueprint",
        {
            "phase": PHASE,
            "effort": "alpha",
            "domain": "ui",
            "requirements": ["R1", "R2"],
            "artifacts": [],
            "standing_constraints": [],
            "template_version": 1,
            "contract_sha256": compute_blueprint_contract_sha256(root, contract, []),
        },
        f"## Contract\n\n{contract}\n\n## Implementation Plan\n\n{plan}\n",
    )
    rendered = _run_brief(root, SUBJECT)
    assert rendered.returncode == 0, rendered.stderr
    assert "## Pinned Artifacts" not in rendered.stdout
    assert "quote the pinned stylesheet" in rendered.stdout

    project.update(work["id"], record_type="score:work-item", payload={"requirements": ["R9"]})
    unknown = _run_brief(root, SUBJECT)
    assert unknown.returncode == 1
    assert "unknown requirement id(s): R9" in unknown.stderr
    assert unknown.stdout == ""
    project.update(work["id"], record_type="score:work-item", payload={"requirements": ["R1"]})

    project.update(
        blueprint["id"],
        record_type=BLUEPRINT_TYPE,
        body=(
            "## Contract\n\n"
            "- **R1:** quote the edited stylesheet\n"
            "- **R2:** do not quote this requirement\n\n"
            f"## Implementation Plan\n\n{plan}\n"
        ),
    )
    mismatched = _run_brief(root, SUBJECT)
    assert mismatched.returncode == 1
    assert "contract_sha256 mismatch" in mismatched.stderr
    assert mismatched.stdout == ""

    project.update(
        blueprint["id"],
        record_type=BLUEPRINT_TYPE,
        payload={"requirements": ["R1", "R1", "R2"]},
    )
    duplicate = _run_brief(root, SUBJECT)
    assert duplicate.returncode == 1
    assert "duplicate requirement ids" in duplicate.stderr
    assert duplicate.stdout == ""


_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR42mNgYGAAAAAEAAHI6uv5AAAAAElFTkSuQmCC"
)
_NOTE = "Approved stylesheet notes.\n"
_REVISED = "NEWER-PIN-SENTINEL\n"


def _run_cli(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO)
    env.pop("ORCHESTRA_STORE", None)
    env.pop("CANON_STORE", None)
    return subprocess.run(
        [sys.executable, "-m", "orchestra.cli", *args],
        capture_output=True,
        text=True,
        cwd=root,
        env=env,
        check=False,
    )


def test_cli_brief_resolves_native_pins_and_names_binary_export(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    project = make_project(root)
    create(project, "score:effort", "alpha", {"goal": "Style the brief", "kind": "deliver"})
    create(
        project,
        "score:phase",
        PHASE,
        {"title": "Tokens", "ordinal": 1, "effort": "alpha"},
        "## Problem\n\nNeed tokens.\n\n## Approach\n\nPin them.\n\n## Exit criteria\n\nThe brief quotes them.\n",
    )
    create(
        project,
        "score:work-item",
        SUBJECT,
        {
            "title": "Style tokens",
            "phase": PHASE,
            "kind": "deliver",
            "assignee": "agent-1",
            "effort": "alpha",
            "requirements": ["R1"],
            "touches": [],
            "write_root": str(root),
        },
        f"## Description\n\n{DESCRIPTION}\n\n## Approach\n\nExport the pinned revisions.\n",
    )
    note = tmp_path / "note.md"
    image = tmp_path / "preview.png"
    note.write_text(_NOTE, encoding="utf-8")
    image.write_bytes(_PNG)
    published_note = _run_cli(root, "artifact", "publish", "note", str(note))
    published_image = _run_cli(root, "artifact", "publish", "preview", str(image))
    assert published_note.returncode == 0, published_note.stderr
    assert published_image.returncode == 0, published_image.stderr
    text_pin = json.loads(published_note.stdout)["id"]
    image_pin = json.loads(published_image.stdout)["id"]
    contract = "- **R1:** quote the pinned notes"
    plan = "Read the pinned revisions."
    body = tmp_path / "blueprint.md"
    body.write_text(
        f"## Contract\n\n{contract}\n\n## Implementation Plan\n\n{plan}\n",
        encoding="utf-8",
    )
    hashed = _run_cli(
        root, "blueprint-hash", str(body), "--artifact-id", text_pin, "--artifact-id", image_pin
    )
    assert hashed.returncode == 0, hashed.stderr
    digest = hashed.stdout.strip()
    create(
        project,
        BLUEPRINT_TYPE,
        "p1-blueprint",
        {
            "phase": PHASE,
            "effort": "alpha",
            "domain": "ui",
            "requirements": ["R1"],
            "artifact_pins": [text_pin, image_pin],
            "standing_constraints": [],
            "template_version": 1,
            "contract_sha256": digest,
        },
        body.read_text(encoding="utf-8"),
    )
    (root / "decoy.md").write_text("CHECKOUT-DECOY\n", encoding="utf-8")
    note.write_text(_REVISED, encoding="utf-8")
    revised = _run_cli(root, "artifact", "publish", "note", str(note), "--supersede", text_pin)
    assert revised.returncode == 0, revised.stderr

    rendered = _run_brief(root, SUBJECT)
    assert rendered.returncode == 0, rendered.stderr
    assert _NOTE.strip() in rendered.stdout
    assert "CHECKOUT-DECOY" not in rendered.stdout
    assert "NEWER-PIN-SENTINEL" not in rendered.stdout
    assert f"### `{text_pin}`" in rendered.stdout
    assert f"orchestra artifact export --id {image_pin}" in rendered.stdout
    exported = tmp_path / "exported.png"
    retrieved = _run_cli(root, "artifact", "export", "--id", image_pin, "--output", str(exported))
    assert retrieved.returncode == 0, retrieved.stderr
    assert exported.read_bytes() == _PNG

    with closing(sqlite3.connect(project.store_path / "canon.db", isolation_level=None)) as db:
        db.execute("DELETE FROM content WHERE digest=?", (content_digest(_NOTE.encode()),))
    missing = _run_brief(root, SUBJECT)
    assert missing.returncode == 1
    assert text_pin in missing.stderr
    assert missing.stdout == ""
