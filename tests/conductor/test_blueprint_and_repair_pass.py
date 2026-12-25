from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from orchestra.canon.backend import open_backend
from orchestra.canon.errors import RecordShapeError
from orchestra.canon.project import Project, open_store
from orchestra.canon.sections import body_section
from orchestra.canon.sync import init_store
from orchestra.canon.types import JsonObject, Record
from orchestra.canon.validation import TransitionError
from orchestra.conductor.verification.repair_pass import (
    REPAIR_OUTCOMES,
    REPAIR_PASS_TYPE,
    phase_repair_passes,
    read_repair_pass,
)
from orchestra.score.planning.artifacts import (
    ArtifactError,
    PinnedArtifact,
    compute_blueprint_contract_sha256,
    load_pinned_artifacts,
    load_verified_blueprint_artifacts,
    render_pinned_artifacts,
)
from orchestra.score.planning.blueprint import (
    BLUEPRINT_DOMAINS,
    BLUEPRINT_TYPE,
    compute_contract_sha256,
    contract_requirements,
    current_blueprint,
    filter_contract_for_requirements,
    read_blueprint,
)
from orchestra.score.planning.requirements import phase_requirements
from orchestra.tools.artifacts import _decode_strict_utf8

_PHASE_BODY = "## Problem\n\nNeed a blueprint.\n\n## Approach\n\nRecord it.\n\n## Exit criteria\n\nReadable.\n"
_CONTRACT = "- **R1:** first requirement\n- **R2:** second requirement"
_PLAN = "Ship the reader."


def _project(tmp_path: Path) -> Project:
    repo = tmp_path / "repo"
    repo.mkdir()
    store = repo / ".canon"
    initialized = init_store(open_backend(store), ["score", "conductor"])
    pinned = initialized["schemas"]
    assert isinstance(pinned, dict)
    assert pinned.get("score") == "2.14.0"
    assert pinned.get("conductor") == "1.11.0"
    project = open_store(repo, store=store)
    assert project.store_path.resolve().is_relative_to(tmp_path.resolve())
    return project


def _seed(project: Project) -> str:
    effort: JsonObject = {"goal": "Deliver the blueprint", "kind": "deliver"}
    project.create(record_type="score:effort", subject="workflow", payload=effort)
    phase: JsonObject = {"title": "Feature", "ordinal": 1, "effort": "workflow"}
    project.create(record_type="score:phase", subject="feature", payload=phase, body=_PHASE_BODY)
    constraint: JsonObject = {"area": "general", "rule": "Use CliTool", "check": "lint"}
    stored = project.create(
        record_type="score:standing-constraint",
        subject="boundaries",
        payload=constraint,
        body="## Basis\n\nSubprocess allowlist.\n",
    )
    return stored["id"]


def _record(
    record_id: str,
    record_type: str,
    subject: str,
    payload: JsonObject,
    body: str,
    *,
    lifecycle_state: str = "active",
    recorded_at: str = "2024-01-01T00:00:00Z",
    relationships: dict[str, list[str]] | None = None,
) -> Record:
    return {
        "id": record_id,
        "record_type": record_type,
        "subject": subject,
        "payload": payload,
        "lifecycle_state": lifecycle_state,
        "relationships": {} if relationships is None else relationships,
        "revision": "rev",
        "recorded_at": recorded_at,
        "body": body,
    }


def _blueprint_record(
    record_id: str = "bp-1",
    *,
    phase: str = "feature",
    domain: str = "general",
    contract: str = "- **R1:** from blueprint",
    plan: str = "Ship the reader.",
    recorded_at: str = "2024-01-01T00:00:00Z",
    lifecycle_state: str = "active",
) -> Record:
    payload: JsonObject = {
        "phase": phase,
        "effort": "workflow",
        "domain": domain,
        "requirements": ["R1"],
        "template_version": 1,
        "contract_sha256": compute_contract_sha256(contract),
    }
    body = f"## Contract\n\n{contract}\n\n## Implementation Plan\n\n{plan}\n"
    return _record(
        record_id,
        BLUEPRINT_TYPE,
        record_id,
        payload,
        body,
        lifecycle_state=lifecycle_state,
        recorded_at=recorded_at,
    )


def _phase_record(weight: str, body: str) -> Record:
    payload: JsonObject = {
        "title": "Feature",
        "ordinal": 1,
        "effort": "workflow",
        "weight": weight,
    }
    return _record("phase-1", "score:phase", "feature", payload, body)


def _specification(body: str) -> Record:
    payload: JsonObject = {
        "weight": "full",
        "phase": "feature",
        "effort": "workflow",
        "requirements": ["R8"],
    }
    return _record("spec-1", "score:specification", "feature-spec", payload, body)


def _repair(
    record_id: str,
    round_number: int,
    *,
    phase: str = "feature",
    relationships: dict[str, list[str]] | None = None,
) -> Record:
    payload: JsonObject = {
        "phase": phase,
        "effort": "workflow",
        "round": round_number,
        "base_revision": "base",
        "result_revision": "head",
        "lanes": ["lane-a"],
        "failure_fingerprints": ["fp"],
        "outcome": "repaired",
    }
    return _record(
        record_id,
        REPAIR_PASS_TYPE,
        record_id,
        payload,
        "## Summary\n\nFixed the cluster.\n",
        relationships=relationships,
    )


def test_blueprint_and_repair_pass_round_trip(tmp_path: Path) -> None:
    assert BLUEPRINT_DOMAINS == ("ui", "api-data", "guard-security", "refactor", "general")
    assert REPAIR_OUTCOMES == ("repaired", "partial", "stalled", "contract-contradiction")
    project = _project(tmp_path)
    constraint_id = _seed(project)
    pinned = project.project_root / "docs" / "contract.md"
    pinned.parent.mkdir(parents=True)
    pinned.write_bytes(b"# contract\n")
    digest = compute_blueprint_contract_sha256(
        project.project_root, _CONTRACT, ["docs/contract.md"]
    )
    blueprint_payload: JsonObject = {
        "phase": "feature",
        "effort": "workflow",
        "domain": "general",
        "requirements": ["R1", "R2"],
        "artifacts": ["docs/contract.md"],
        "standing_constraints": [constraint_id],
        "protected_paths": ["orchestra/canon/"],
        "template_version": 1,
        "contract_sha256": digest,
    }
    created = project.create(
        record_type=BLUEPRINT_TYPE,
        subject="feature",
        payload=blueprint_payload,
        body=f"## Contract\n\n{_CONTRACT}\n\n## Implementation Plan\n\n{_PLAN}\n",
    )
    updated = project.update(
        created["id"],
        record_type=BLUEPRINT_TYPE,
        payload={"domain": "ui"},
        body=f"## Contract\n\n{_CONTRACT}\n\n## Implementation Plan\n\nRevise the plan.\n",
    )
    fetched = project.get(updated["id"], BLUEPRINT_TYPE)
    listed = project.list(BLUEPRINT_TYPE)
    assert project.validate() == []
    assert [record["id"] for record in listed] == [created["id"]]
    model = read_blueprint(fetched)
    assert model.domain == "ui"
    assert model.phase == "feature"
    assert model.effort == "workflow"
    assert model.requirements == ("R1", "R2")
    assert model.artifacts == ("docs/contract.md",)
    assert model.standing_constraints == (constraint_id,)
    assert model.protected_paths == ("orchestra/canon/",)
    assert model.contract == _CONTRACT
    assert model.implementation_plan == "Revise the plan."
    assert model.contract_sha256 == digest

    repair_payload: JsonObject = {
        "phase": "feature",
        "effort": "workflow",
        "round": 1,
        "base_revision": "abc123",
        "result_revision": "def456",
        "lanes": ["lane-a"],
        "commits": ["c1"],
        "failure_fingerprints": ["fp1"],
        "addressed": ["fp1"],
        "outcome": "repaired",
        "duration_s": 1.5,
    }
    repair = project.create(
        record_type=REPAIR_PASS_TYPE,
        subject="feature-repair",
        payload=repair_payload,
        body="## Summary\n\nFixed the cluster.\n",
    )
    with pytest.raises(TransitionError):
        project.update(repair["id"], record_type=REPAIR_PASS_TYPE, payload={"round": 2})
    corrected = project.correct(
        repair["id"],
        record_type=REPAIR_PASS_TYPE,
        payload={"round": 2, "outcome": "partial", "result_revision": "fff999"},
    )
    successor = corrected["record"]
    fetched_repair = project.get(successor["id"], REPAIR_PASS_TYPE)
    assert project.validate() == []
    assert {record["id"] for record in project.list(REPAIR_PASS_TYPE)} == {
        repair["id"],
        successor["id"],
    }
    read = read_repair_pass(fetched_repair)
    assert read.round == 2
    assert read.outcome == "partial"
    assert read.duration_s == 1.5
    assert read.summary == "Fixed the cluster."
    assert [
        (item.round, item.record["id"])
        for item in phase_repair_passes(project.records(), "feature")
    ] == [(2, successor["id"])]


def test_read_blueprint_and_current_blueprint() -> None:
    older = _blueprint_record("old", domain="ui", recorded_at="2020-01-01T00:00:00Z")
    newer = _blueprint_record("new", domain="api-data", recorded_at="2024-06-01T00:00:00Z")
    superseded = _blueprint_record(
        "gone",
        domain="refactor",
        recorded_at="2026-01-01T00:00:00Z",
        lifecycle_state="superseded",
    )
    other = _blueprint_record("other", phase="other", recorded_at="2027-01-01T00:00:00Z")
    found = current_blueprint([older, superseded, other, newer], "feature")
    assert found is not None
    assert found.record["id"] == "new"
    assert found.domain == "api-data"
    assert found.contract == "- **R1:** from blueprint"
    assert found.implementation_plan == "Ship the reader."
    assert found.artifacts == ()
    assert current_blueprint([other], "feature") is None

    missing_domain: Record = {
        **newer,
        "payload": {key: value for key, value in newer["payload"].items() if key != "domain"},
    }
    with pytest.raises(RecordShapeError):
        read_blueprint(missing_domain)
    bad_domain: Record = {**newer, "payload": {**newer["payload"], "domain": "mobile"}}
    with pytest.raises(RecordShapeError):
        read_blueprint(bad_domain)
    missing_plan: Record = {**newer, "body": "## Contract\n\nOnly the contract.\n"}
    with pytest.raises(RecordShapeError):
        read_blueprint(missing_plan)


def test_read_blueprint_rejects_requirement_mismatches() -> None:
    record = _blueprint_record()
    duplicated: Record = {
        **record,
        "payload": {**record["payload"], "requirements": ["R1", "R1"]},
    }
    with pytest.raises(RecordShapeError, match="contains duplicate requirement ids"):
        read_blueprint(duplicated)

    swapped: Record = {
        **record,
        "payload": {**record["payload"], "requirements": ["R2"]},
    }
    with pytest.raises(RecordShapeError, match="missing R1; extra R2"):
        read_blueprint(swapped)

    both: Record = {
        **record,
        "payload": {**record["payload"], "requirements": ["R1", "R9"]},
    }
    with pytest.raises(RecordShapeError, match="extra R9"):
        read_blueprint(both)


def test_contract_requirements_and_phase_precedence() -> None:
    body = "\n".join(
        [
            "- **R1:** colon inside",
            "- **R2**: colon outside",
            "* **R3:** star bold",
            "* **R7**: star outside",
            "- R4: plain dash",
            "* R5: plain star",
            "R6: plain",
            "- **R1:** duplicate",
        ]
    )
    assert contract_requirements(body) == [
        ("R1", "colon inside"),
        ("R2", "colon outside"),
        ("R3", "star bold"),
        ("R7", "star outside"),
        ("R4", "plain dash"),
        ("R5", "plain star"),
        ("R6", "plain"),
    ]
    source = "\n".join(
        [
            "### Requirements",
            "",
            "- **R1:** keep me",
            "  with detail",
            "",
            "- **R2:** drop me",
            "  drop detail",
            "",
            "* R3: star keep",
            "",
            "R4: plain drop",
            "",
            "### Domain Addendum",
            "",
            "Stay general.",
            "",
            "### Non-goals & Invariants",
            "",
            "- no extra scope",
        ]
    )
    assert filter_contract_for_requirements(source, ["R1", "R3"]) == "\n".join(
        [
            "### Requirements",
            "",
            "- **R1:** keep me",
            "  with detail",
            "",
            "",
            "* R3: star keep",
            "",
            "",
            "### Domain Addendum",
            "",
            "Stay general.",
            "",
            "### Non-goals & Invariants",
            "",
            "- no extra scope",
        ]
    )
    nested = "\n".join(
        [
            "- **R1:** parent",
            "  extra",
            "  - **R2:** child",
            "    nested",
        ]
    )
    assert filter_contract_for_requirements(nested, ["R2"]) == "\n".join(
        ["  - **R2:** child", "    nested"]
    )
    padded = "\n- **R1:** keep\n\n"
    assert filter_contract_for_requirements(padded, []) == padded.strip()

    separated = "\n".join(
        [
            "- **R1:** keep",
            "  first",
            "",
            "  second paragraph",
            "",
            "- **R2:** drop",
            "  drop first",
            "",
            "  drop second",
            "",
            "### Tail",
            "",
            "kept",
        ]
    )
    assert filter_contract_for_requirements(separated, ["R1"]) == "\n".join(
        [
            "- **R1:** keep",
            "  first",
            "",
            "  second paragraph",
            "",
            "",
            "### Tail",
            "",
            "kept",
        ]
    )
    only_second = filter_contract_for_requirements(separated, ["R2"])
    assert "second paragraph" not in only_second
    assert "drop first" in only_second
    assert "drop second" in only_second
    assert "### Tail" in only_second
    with pytest.raises(ValueError, match=r"unknown requirement id\(s\): R9, R8"):
        filter_contract_for_requirements(separated, ["R1", "R9", "R9", "R8"])

    light = (
        "## Problem\n\nP.\n\n## Requirements\nR9: from phase\n\n"
        "## Approach\n\nA.\n\n## Exit criteria\n\nE.\n"
    )
    spec = "## Requirements\nR8: from spec\n"
    blueprint = _blueprint_record()
    assert phase_requirements(
        [_phase_record("light", light), _specification(spec), blueprint], "feature"
    ) == [("R1", "from blueprint")]
    assert phase_requirements([_phase_record("light", light), _specification(spec)], "feature") == [
        ("R9", "from phase")
    ]
    assert phase_requirements([_phase_record("full", light), _specification(spec)], "feature") == [
        ("R8", "from spec")
    ]
    stale = _blueprint_record(lifecycle_state="superseded", recorded_at="2026-01-01T00:00:00Z")
    assert phase_requirements(
        [_phase_record("full", light), _specification(spec), stale], "feature"
    ) == [("R8", "from spec")]


def _framed(*parts: bytes) -> bytes:
    return b"".join(len(part).to_bytes(8, "big") + part for part in parts)


def test_contract_sha256_changes_with_contract_or_artifacts_only() -> None:
    digest = compute_contract_sha256("Line  \r\n\n", {"b": b"2", "a": b"1"})
    payload = _framed(b"contract", b"Line", b"a", b"1", b"b", b"2")
    assert digest == "sha256:" + hashlib.sha256(payload).hexdigest()
    assert compute_contract_sha256("a\r\nb  ") == compute_contract_sha256("a\nb")
    assert compute_contract_sha256("\n\na\n\n") == compute_contract_sha256("a")
    assert compute_contract_sha256("a\n\nb") != compute_contract_sha256("a\nb")
    assert compute_contract_sha256("a", {}) == compute_contract_sha256("a")
    assert compute_contract_sha256("a", {"f": b"1"}) != compute_contract_sha256("a")
    assert compute_contract_sha256("a", {"f": b"1"}) != compute_contract_sha256("a", {"f": b"2"})
    assert compute_contract_sha256("a", {"b": b"1", "a": b"2"}) == compute_contract_sha256(
        "a", {"a": b"2", "b": b"1"}
    )
    first = "## Contract\n\nLocked\n\n## Implementation Plan\n\nShip it.\n"
    second = "## Contract\n\nLocked\n\n## Implementation Plan\n\nRewrite it.\n"
    assert compute_contract_sha256(body_section(first, "Contract")) == compute_contract_sha256(
        body_section(second, "Contract")
    )
    assert compute_contract_sha256(body_section(first, "Contract")) != compute_contract_sha256(
        body_section(second, "Implementation Plan")
    )


def test_pinned_artifacts_and_blueprint_hash(tmp_path: Path) -> None:
    root = tmp_path / "root"
    nested = root / "docs"
    nested.mkdir(parents=True)
    note = nested / "note.md"
    note.write_text("hello\n", encoding="utf-8")
    script = root / "app.py"
    script.write_bytes(b"print('x')\n")
    blob = root / "blob.bin"
    blob.write_bytes(b"\xff\xfe")
    real = root / "real.txt"
    real.write_text("ok", encoding="utf-8")
    alias = root / "alias.txt"
    alias.symlink_to("real.txt")
    loaded = load_pinned_artifacts(root, ["docs/note.md", "app.py", "blob.bin", "alias.txt"])
    assert [item.path for item in loaded] == ["docs/note.md", "app.py", "blob.bin", "alias.txt"]
    assert loaded[0].text == "hello\n"
    assert loaded[0].sha256 == hashlib.sha256(b"hello\n").hexdigest()
    assert loaded[2].text is None
    assert loaded[2].size == 2
    assert loaded[3].text == "ok"
    rendered = render_pinned_artifacts(loaded[:3])
    assert rendered.startswith("### `docs/note.md`\n\n```markdown\nhello\n```")
    assert "```python\nprint('x')\n```" in rendered
    assert f"_Binary artifact (2 bytes, sha256:{loaded[2].sha256})_" in rendered
    assert render_pinned_artifacts(()) == ""
    fenced = PinnedArtifact(path="note.py", sha256="abc", size=1, text="```\ncode\n```")
    assert "````python\n" in render_pinned_artifacts([fenced])

    contract = "Locked\n"
    first = compute_blueprint_contract_sha256(root, contract, ["docs/note.md"])
    assert first == compute_contract_sha256(contract, {"docs/note.md": b"hello\n"})
    note.write_bytes(b"changed\n")
    second = compute_blueprint_contract_sha256(root, contract, ["docs/note.md"])
    assert second != first
    assert compute_blueprint_contract_sha256(root, "Changed\n", ["docs/note.md"]) != second
    assert compute_blueprint_contract_sha256(root, contract, []) == compute_contract_sha256(
        contract
    )

    outside = tmp_path / "secret.txt"
    outside.write_text("nope", encoding="utf-8")
    (root / "linked").symlink_to(outside)
    with pytest.raises(ArtifactError) as missing:
        load_pinned_artifacts(root, ["gone.md"])
    assert str(missing.value) == "missing pinned artifact: gone.md"
    with pytest.raises(ArtifactError):
        load_pinned_artifacts(root, ["../secret.txt"])
    with pytest.raises(ArtifactError):
        load_pinned_artifacts(root, ["linked"])
    with pytest.raises(ArtifactError):
        compute_blueprint_contract_sha256(root, contract, ["../secret.txt"])
    with pytest.raises(ArtifactError):
        compute_blueprint_contract_sha256(root, contract, ["linked"])


def test_decode_strict_utf8_accepts_only_round_tripping_text(tmp_path: Path) -> None:
    assert _decode_strict_utf8(b"hello\n") == "hello\n"
    assert _decode_strict_utf8("héllo".encode()) == "héllo"
    assert _decode_strict_utf8(b"\xef\xbf\xbd") == "\ufffd"
    assert _decode_strict_utf8("ok\ufffd".encode()) == "ok\ufffd"
    assert _decode_strict_utf8(b"\xc0\x80") is None
    assert _decode_strict_utf8(b"\xc0\xaf") is None
    assert _decode_strict_utf8(b"\xe0\x80\xaf") is None
    assert _decode_strict_utf8(b"\xed\xa0\x80") is None
    assert _decode_strict_utf8(b"\xed\xbf\xbf") is None
    assert _decode_strict_utf8(b"\xff\xfe") is None
    assert _decode_strict_utf8(b"ok\xff") is None

    root = tmp_path / "root"
    root.mkdir()
    (root / "ok.txt").write_bytes(b"\xef\xbf\xbd")
    (root / "bad.bin").write_bytes(b"\xed\xa0\x80")
    loaded = load_pinned_artifacts(root, ["ok.txt", "bad.bin"])
    assert loaded[0].text == "\ufffd"
    assert loaded[1].text is None


def _pinned_blueprint(contract: str, digest: str) -> Record:
    record = _blueprint_record(contract=contract)
    payload: JsonObject = {
        **record["payload"],
        "artifacts": ["docs/note.md"],
        "contract_sha256": digest,
    }
    record["payload"] = payload
    return record


def test_load_verified_blueprint_artifacts_rejects_stale_bytes_and_contract(
    tmp_path: Path,
) -> None:
    root = tmp_path / "root"
    note = root / "docs" / "note.md"
    note.parent.mkdir(parents=True)
    note.write_bytes(b"hello\n")
    contract = "- **R1:** locked"
    digest = compute_blueprint_contract_sha256(root, contract, ["docs/note.md"])
    blueprint = read_blueprint(_pinned_blueprint(contract, digest))
    loaded = load_verified_blueprint_artifacts(root, blueprint)
    assert [item.text for item in loaded] == ["hello\n"]

    note.write_bytes(b"edited\n")
    with pytest.raises(ArtifactError, match="contract_sha256 mismatch for phase 'feature'"):
        load_verified_blueprint_artifacts(root, blueprint)

    note.write_bytes(b"hello\n")
    edited = read_blueprint(_pinned_blueprint("- **R1:** edited", digest))
    with pytest.raises(ArtifactError, match="contract_sha256 mismatch for phase 'feature'"):
        load_verified_blueprint_artifacts(root, edited)

    empty_contract = "- **R1:** text only"
    empty = read_blueprint(_blueprint_record(contract=empty_contract))
    assert empty.artifacts == ()
    assert load_verified_blueprint_artifacts(root, empty) == ()
    tampered = _blueprint_record(contract="- **R1:** tampered")
    tampered["payload"] = {**tampered["payload"], "contract_sha256": empty.contract_sha256}
    with pytest.raises(ArtifactError, match="contract_sha256 mismatch for phase 'feature'"):
        load_verified_blueprint_artifacts(root, read_blueprint(tampered))


def test_repair_pass_order_excludes_corrected_predecessors() -> None:
    model = read_repair_pass(_repair("rec-a", 1))
    assert model.round == 1
    assert model.duration_s is None
    assert model.commits == ()
    assert model.lanes == ("lane-a",)
    assert model.summary == "Fixed the cluster."
    timed = _repair("rec-d", 3)
    with_duration: Record = {**timed, "payload": {**timed["payload"], "duration_s": 2}}
    assert read_repair_pass(with_duration).duration_s == 2.0
    bad_outcome: Record = {**timed, "payload": {**timed["payload"], "outcome": "retried"}}
    with pytest.raises(RecordShapeError):
        read_repair_pass(bad_outcome)
    missing_summary: Record = {**timed, "body": "No summary heading.\n"}
    with pytest.raises(RecordShapeError):
        read_repair_pass(missing_summary)

    corrected = _repair("rec-x", 1)
    corrector = _repair("rec-z", 9, phase="other", relationships={"corrects": ["rec-x"]})
    passes = phase_repair_passes(
        [
            _repair("rec-b", 2),
            _repair("rec-c", 1),
            corrected,
            _repair("rec-a", 1),
            corrector,
            _repair("rec-q", 1, phase="other"),
        ],
        "feature",
    )
    assert [(item.round, item.record["id"]) for item in passes] == [
        (1, "rec-a"),
        (1, "rec-c"),
        (2, "rec-b"),
    ]
