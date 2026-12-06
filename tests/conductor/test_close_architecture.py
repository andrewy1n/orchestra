from __future__ import annotations

import json
from pathlib import Path

import pytest
from conductor_support import CLOSE_PHASE as PHASE
from conductor_support import Landed, _git, make_landed

from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.phases.progress import close
from orchestra.score.planning.blueprint import compute_contract_sha256

_CONTRACT = "- **R1:** close applies architecture updates"
_PLAN = "Apply the updates on close."
_COMPONENT_BODY = "## Responsibility\n\nOwns catalog data.\n"
_INTERFACE_BODY = "## Provides\n\nServes catalog callers.\n"
_DECISION_BODY = "## Rationale\n\nKeeps reads local.\n"
_CONSTRAINT_BODY = "## Basis\n\nAdapters only.\n"
_ARCHITECTURE_TYPES = (
    "composer:component",
    "composer:interface",
    "composer:architecture-decision",
    "score:standing-constraint",
)


@pytest.fixture
def merged(tmp_path: Path) -> Landed:
    return make_landed(tmp_path)


def _close(landed: Landed) -> close.CloseResult:
    return landed.close(landed.states("MERGED"))


def _blueprint(project: Project, section: str | None) -> None:
    parts = [
        f"## Contract\n\n{_CONTRACT}",
        f"## Implementation Plan\n\n{_PLAN}",
    ]
    if section is not None:
        parts.append(f"## Architecture Updates\n\n{section}")
    project.create(
        record_type="score:blueprint",
        subject=f"{PHASE}-blueprint",
        payload={
            "phase": PHASE,
            "effort": "alpha",
            "domain": "general",
            "requirements": ["R1"],
            "contract_sha256": compute_contract_sha256(_CONTRACT),
        },
        body="\n\n".join(parts) + "\n",
    )


def _item(op: str, record_type: str, subject: str, payload: JsonObject, body: str) -> JsonObject:
    return {"op": op, "type": record_type, "subject": subject, "payload": payload, "body": body}


def _updates(*items: JsonObject) -> str:
    return json.dumps(list(items), indent=2)


def _matching(project: Project, record_type: str, subject: str) -> list[Record]:
    return [
        record
        for record in project.records()
        if record["record_type"] == record_type and record["subject"] == subject
    ]


def _active_architecture(project: Project) -> list[Record]:
    return [
        record
        for record in project.records()
        if record["record_type"] in _ARCHITECTURE_TYPES and record["lifecycle_state"] == "active"
    ]


def _artifact(repo: Path, phase: str = PHASE) -> Path:
    return repo / ".orchestra" / "artifacts" / phase / "note.txt"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_close_applies_architecture_updates_and_leaves_position(merged: Landed) -> None:
    _blueprint(
        merged.project,
        _updates(
            _item("create", "composer:component", "catalog", {"area": "general"}, _COMPONENT_BODY),
            _item(
                "create",
                "composer:interface",
                "catalog-api",
                {"connects": ["catalog"]},
                _INTERFACE_BODY,
            ),
            _item(
                "create",
                "composer:architecture-decision",
                "local-catalog",
                {"status": "accepted", "affects": ["catalog"]},
                _DECISION_BODY,
            ),
            _item(
                "create",
                "score:standing-constraint",
                "adapter-boundary",
                {
                    "area": "general",
                    "rule": "Only adapters touch the store.",
                    "check": "scripts/check-adapters",
                },
                _CONSTRAINT_BODY,
            ),
        ),
    )

    result = _close(merged)

    component = merged.project.resolve("composer:component", "catalog")
    interface = merged.project.resolve("composer:interface", "catalog-api")
    decision = merged.project.resolve("composer:architecture-decision", "local-catalog")
    constraint = merged.project.resolve("score:standing-constraint", "adapter-boundary")
    assert component["payload"] == {"area": "general"}
    assert "Owns catalog data." in (component.get("body") or "")
    assert interface["payload"] == {"connects": ["catalog"]}
    assert "Serves catalog callers." in (interface.get("body") or "")
    assert decision["payload"] == {"status": "accepted", "affects": ["catalog"]}
    assert "Keeps reads local." in (decision.get("body") or "")
    assert constraint["payload"]["rule"] == "Only adapters touch the store."
    assert "Adapters only." in (constraint.get("body") or "")
    assert "created composer:component catalog" in result.actions
    assert "created score:standing-constraint adapter-boundary" in result.actions
    assert merged.project.list("score:position") == []
    assert merged.project.resolve("score:phase", PHASE)["lifecycle_state"] == "done"


def test_close_architecture_updates_are_idempotent(merged: Landed) -> None:
    _blueprint(
        merged.project,
        _updates(
            _item("create", "composer:component", "catalog", {"area": "general"}, _COMPONENT_BODY)
        ),
    )

    _close(merged)
    created = merged.project.resolve("composer:component", "catalog")
    second = _close(merged)

    assert second.actions == ()
    assert "nothing left to do" in second.message
    again = merged.project.resolve("composer:component", "catalog")
    assert again["revision"] == created["revision"]
    assert len(_matching(merged.project, "composer:component", "catalog")) == 1


@pytest.mark.parametrize("section", ["NO_BLUEPRINT", "NO_SECTION", "", "none", "[]"])
def test_close_writes_no_architecture_records_without_updates(merged: Landed, section: str) -> None:
    if section == "NO_SECTION":
        _blueprint(merged.project, None)
    elif section != "NO_BLUEPRINT":
        _blueprint(merged.project, section)

    _close(merged)

    assert _active_architecture(merged.project) == []
    assert merged.project.resolve("score:phase", PHASE)["lifecycle_state"] == "done"


def test_create_is_a_noop_when_the_active_record_matches(merged: Landed) -> None:
    existing = merged.project.create(
        record_type="composer:component",
        subject="catalog",
        payload={"area": "general"},
        body=_COMPONENT_BODY,
    )
    _blueprint(
        merged.project,
        _updates(
            _item("create", "composer:component", "catalog", {"area": "general"}, _COMPONENT_BODY)
        ),
    )

    result = _close(merged)

    assert (
        merged.project.resolve("composer:component", "catalog")["revision"] == existing["revision"]
    )
    assert "created composer:component catalog" not in result.actions
    assert len(_matching(merged.project, "composer:component", "catalog")) == 1


def test_create_fails_when_the_active_record_differs(merged: Landed) -> None:
    existing = merged.project.create(
        record_type="composer:component",
        subject="catalog",
        payload={"area": "general"},
        body=_COMPONENT_BODY,
    )
    _blueprint(
        merged.project,
        _updates(
            _item(
                "create",
                "composer:component",
                "catalog",
                {"area": "interfaces"},
                _COMPONENT_BODY,
            )
        ),
    )
    artifact = _artifact(merged.repo)
    _write(artifact, "keep")

    with pytest.raises(close.CloseError, match="different contents"):
        _close(merged)

    assert (
        merged.project.resolve("composer:component", "catalog")["revision"] == existing["revision"]
    )
    assert merged.phase_tree.is_dir()
    assert merged.project.resolve("score:phase", PHASE)["lifecycle_state"] != "done"
    assert artifact.read_text(encoding="utf-8") == "keep"


def test_supersede_skips_an_unchanged_record(merged: Landed) -> None:
    existing = merged.project.create(
        record_type="composer:component",
        subject="catalog",
        payload={"area": "general"},
        body=_COMPONENT_BODY,
    )
    _blueprint(
        merged.project,
        _updates(
            _item(
                "supersede",
                "composer:component",
                "catalog",
                {"area": "general"},
                _COMPONENT_BODY,
            )
        ),
    )

    result = _close(merged)

    assert (
        merged.project.resolve("composer:component", "catalog")["revision"] == existing["revision"]
    )
    assert "superseded composer:component catalog" not in result.actions
    assert len(_matching(merged.project, "composer:component", "catalog")) == 1


def test_supersede_writes_only_when_the_record_differs(merged: Landed) -> None:
    existing = merged.project.create(
        record_type="composer:component",
        subject="catalog",
        payload={"area": "general"},
        body=_COMPONENT_BODY,
    )
    _blueprint(
        merged.project,
        _updates(
            _item(
                "supersede",
                "composer:component",
                "catalog",
                {"area": "interfaces"},
                "## Responsibility\n\nOwns interface data.\n",
            )
        ),
    )

    first = _close(merged)
    updated = merged.project.resolve("composer:component", "catalog")

    assert updated["id"] != existing["id"]
    assert updated["payload"] == {"area": "interfaces"}
    assert "Owns interface data." in (updated.get("body") or "")
    assert "superseded composer:component catalog" in first.actions
    predecessor = next(
        record for record in merged.project.records() if record["id"] == existing["id"]
    )
    assert predecessor["lifecycle_state"] == "superseded"

    second = _close(merged)

    assert second.actions == ()
    assert (
        merged.project.resolve("composer:component", "catalog")["revision"] == updated["revision"]
    )
    assert len(_matching(merged.project, "composer:component", "catalog")) == 2


def test_supersede_fails_without_an_active_record(merged: Landed) -> None:
    _blueprint(
        merged.project,
        _updates(
            _item(
                "supersede", "composer:component", "catalog", {"area": "general"}, _COMPONENT_BODY
            )
        ),
    )

    with pytest.raises(close.CloseError, match="no active record"):
        _close(merged)

    assert _matching(merged.project, "composer:component", "catalog") == []
    assert merged.phase_tree.is_dir()
    assert merged.project.resolve("score:phase", PHASE)["lifecycle_state"] != "done"


@pytest.mark.parametrize(
    ("section", "match"),
    [
        ("not json", "not valid JSON"),
        ('{"op": "create"}', "JSON list"),
        (
            json.dumps(
                [
                    {
                        "op": "delete",
                        "type": "composer:component",
                        "subject": "catalog",
                        "payload": {"area": "general"},
                        "body": _COMPONENT_BODY,
                    }
                ]
            ),
            "unknown op",
        ),
        (
            json.dumps(
                [
                    {
                        "op": "create",
                        "type": "score:position",
                        "subject": "alpha",
                        "payload": {"position": "closed", "scope": "effort"},
                        "body": "",
                    }
                ]
            ),
            "unknown type",
        ),
    ],
)
def test_close_rejects_bad_architecture_updates(merged: Landed, section: str, match: str) -> None:
    _blueprint(merged.project, section)
    artifact = _artifact(merged.repo)
    _write(artifact, "keep")

    with pytest.raises(close.CloseError, match=match):
        _close(merged)

    assert merged.project.list("score:position") == []
    assert _active_architecture(merged.project) == []
    assert merged.phase_tree.is_dir()
    assert artifact.read_text(encoding="utf-8") == "keep"
    assert merged.project.resolve("score:phase", PHASE)["lifecycle_state"] != "done"


def test_close_removes_tracked_artifacts_without_committing_or_deleting_docs(
    merged: Landed,
) -> None:
    repo = merged.repo
    artifact = _artifact(repo)
    docs = repo / "docs" / "guide.md"
    other = _artifact(repo, "other")
    _write(artifact, "note")
    _write(docs, "guide")
    _write(other, "keep")
    _git(repo, "add", ".orchestra", "docs")
    _git(repo, "commit", "-qm", "track artifacts and docs")
    head = _git(repo, "rev-parse", "HEAD")

    result = _close(merged)

    assert not artifact.exists()
    assert not artifact.parent.exists()
    assert docs.read_text(encoding="utf-8") == "guide"
    assert other.read_text(encoding="utf-8") == "keep"
    assert _git(repo, "rev-parse", "HEAD") == head
    assert _git(repo, "diff", "--cached", "--name-only").splitlines() == [
        f".orchestra/artifacts/{PHASE}/note.txt"
    ]
    assert f"removed artifacts .orchestra/artifacts/{PHASE}" in result.actions
    assert "docs/" not in "\n".join(result.actions)


def test_close_leaves_artifact_deletion_unstaged_when_the_index_has_other_changes(
    merged: Landed,
) -> None:
    repo = merged.repo
    artifact = _artifact(repo)
    _write(artifact, "note")
    _git(repo, "add", ".orchestra")
    _git(repo, "commit", "-qm", "track artifacts")
    _write(repo / "staged.txt", "staged")
    _git(repo, "add", "staged.txt")

    _close(merged)

    assert not artifact.exists()
    assert _git(repo, "diff", "--cached", "--name-only").splitlines() == ["staged.txt"]
    assert _git(repo, "diff", "--name-only").splitlines() == [
        f".orchestra/artifacts/{PHASE}/note.txt"
    ]


def test_close_deletes_untracked_artifacts_and_keeps_docs(merged: Landed) -> None:
    repo = merged.repo
    artifact = _artifact(repo)
    docs = repo / "docs" / "guide.md"
    other = _artifact(repo, "other")
    _write(artifact, "note")
    _write(docs, "guide")
    _write(other, "keep")
    head = _git(repo, "rev-parse", "HEAD")

    _close(merged)

    assert not artifact.exists()
    assert not artifact.parent.exists()
    assert docs.read_text(encoding="utf-8") == "guide"
    assert other.read_text(encoding="utf-8") == "keep"
    assert _git(repo, "rev-parse", "HEAD") == head
    assert _git(repo, "diff", "--cached", "--name-only") == ""


def test_refused_close_keeps_artifacts(merged: Landed) -> None:
    artifact = _artifact(merged.repo)
    _write(artifact, "keep")
    (merged.task_tree / "scratch.txt").write_text("x", encoding="utf-8")

    result = _close(merged)

    assert result.refusals
    assert artifact.read_text(encoding="utf-8") == "keep"
