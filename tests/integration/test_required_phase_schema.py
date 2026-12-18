from __future__ import annotations

import json
from pathlib import Path

import pytest
from canon_support import make_project, seed_effort

from orchestra.canon.backend import open_backend
from orchestra.canon.cli import main
from orchestra.canon.project import Project
from orchestra.canon.record import base_record
from orchestra.canon.revision import with_revision
from orchestra.canon.types import JsonObject


@pytest.mark.parametrize(
    ("record_type", "payload", "removed_field"),
    [
        ("score:work-item", {"title": "Task", "assignee": "", "effort": "alpha"}, None),
        (
            "tuner:check-run",
            {
                "criterion_id": "criterion",
                "revision": "head",
                "result": "pass",
                "method": "check",
                "signed_by": "runner",
            },
            "signed_note",
        ),
    ],
)
def test_create_checks_phase_and_removed_fields(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    record_type: str,
    payload: JsonObject,
    removed_field: str | None,
) -> None:
    project = make_project(tmp_path / "repo")
    seed_effort(project)
    body = "\n\n".join(
        f"## {section}\n\nText." for section in project.schemas().types[record_type].sections
    )

    def create(subject: str, fields: JsonObject) -> tuple[int, str]:
        code = main(
            [
                "--root",
                str(project.project_root),
                "--store",
                str(project.store_path),
                "create",
                "--type",
                record_type,
                "--subject",
                subject,
                "--payload",
                json.dumps(fields),
                "--body",
                body,
            ]
        )
        output = capsys.readouterr()
        return code, output.out + output.err

    if record_type.startswith("score:"):
        code, output = create("missing", payload)
        assert code != 0 and "phase" in output, output
        for subject, phase in (("incidental", ""), ("planned", "p1")):
            code, output = create(subject, {**payload, "phase": phase})
            assert code == 0, output
        code, output = create("blank-size", {**payload, "phase": "p1", "size": ""})
        assert code != 0 and "'size'" in output, output

    if removed_field is not None:
        code, output = create("valid", payload)
        assert code == 0, output
        code, output = create("removed-field", {**payload, removed_field: "obsolete"})
        assert code != 0 and removed_field in output, output


def _seed_acceptance(project: Project, subject: str, payload: JsonObject) -> None:
    type_def = project.schemas().types["score:acceptance"]
    body = "\n\n".join(f"## {name}\n\nText." for name in type_def.sections)
    backend = open_backend(project.store_path)
    record = base_record(
        type_def,
        subject=subject,
        payload=payload,
        record_id=backend.new_id(),
        body=body,
        lifecycle_state=None,
        relationships=None,
    )
    backend.create_record(with_revision(record))


@pytest.mark.parametrize(
    ("extra", "failing_field"),
    [
        ({}, "phase"),
        ({"phase": "p1", "claim": "obsolete"}, "claim"),
        ({"phase": ""}, None),
        ({"phase": "p1"}, None),
    ],
)
def test_validate_checks_seeded_acceptance(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    extra: JsonObject,
    failing_field: str | None,
) -> None:
    project = make_project(tmp_path / "repo")
    seed_effort(project)
    payload: JsonObject = {
        "method": "check",
        "effort": "alpha",
        "verify_command": "true",
        **extra,
    }
    _seed_acceptance(project, "seeded", payload)

    code = main(
        ["--root", str(project.project_root), "--store", str(project.store_path), "validate"]
    )
    output = capsys.readouterr()

    if failing_field is None:
        assert code == 0, output.out + output.err
    else:
        assert code != 0 and failing_field in output.out + output.err
