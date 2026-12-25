import json
from pathlib import Path

from canon_support import create, make_project, seed_effort

from orchestra.canon.backend import open_backend
from orchestra.canon.types import JsonObject
from orchestra.conductor.verification.review.review_brief import build_review_brief


def test_review_brief_without_a_blueprint_excludes_inactive_records(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    schema = project.schemas().modules["score"]
    schema["retired_types"] = []
    open_backend(project.store_path).write_snapshot("score", json.dumps(schema))
    seed_effort(project)
    payloads: dict[str, JsonObject] = {
        "work-item": {"title": "p1-work-item", "assignee": ""},
        "acceptance": {"method": "manual", "verify_command": ""},
        "specification": {"weight": "full", "requirements": []},
        "design": {"decisions": []},
    }
    for kind, payload in payloads.items():
        original = create(
            project, f"score:{kind}", f"p1-{kind}", {**payload, "phase": "p1", "effort": "alpha"}
        )
        body = original.get("body") or "Text."
        project.supersede(original["id"], body=body.replace("Text.", f"Current {kind}."))

    brief = build_review_brief(
        project,
        tmp_path,
        base="HEAD",
        phase_head="HEAD",
        phase="p1",
        architecture_context=lambda _records, _paths: ("", frozenset[str]()),
    )

    for kind in payloads:
        assert brief.count(f"**p1-{kind}**") == 1
        assert f"Current {kind}." in brief
    assert "Text." not in brief
