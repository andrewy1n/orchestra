"""Current evidence records validate. Retired evidence types cannot be created."""

from __future__ import annotations

import json

import helpers as h

EFFORT = "workflow-loop"


def _body(record_def: dict[str, object], fills: dict[str, str] | None = None) -> str | None:
    required = record_def.get("required_sections") or []
    if not isinstance(required, list) or not required:
        return None
    written = fills or {}
    parts = [
        f"## {name}\n\n{written.get(name, f'placeholder for {name}.')}"
        for name in required
        if isinstance(name, str)
    ]
    return "\n\n".join(parts)


def _create(cli, defs, record_type: str, subject: str, payload: dict[str, object]) -> dict:
    payload = h.with_rels(cli, payload, None)
    h.ensure_refs(cli, defs, defs[record_type], payload)
    args = ["create", "--type", record_type, "--subject", subject, "--payload", json.dumps(payload)]
    body = _body(defs[record_type])
    if body:
        args.extend(["--body", body])
    result = cli(*args)
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)["record"]


def _assert_valid(cli) -> None:
    result = cli("validate")
    assert result.returncode == 0, result.stdout + result.stderr
    payload = json.loads(result.stdout)
    assert payload.get("status") == "valid", payload


def test_check_run_result_and_method_are_contract_enums(cli, resolved_contract):
    defs = h.record_defs_by_id(resolved_contract)
    check_def = defs["tuner:check-run"]
    assert check_def["payload_enum"]["result"] == [
        "pass",
        "fail",
        "blocked",
        "insufficient",
        "skip",
    ]
    assert check_def["payload_enum"]["method"] == ["tdd", "check", "manual", "review"]
    for field in (
        "exit_code",
        "duration_s",
        "output_sha256",
        "runner",
        "diff_sha256",
    ):
        assert field in check_def["payload"]
        assert field in check_def["optional_payload"]

    _create(
        cli,
        defs,
        "score:phase",
        "enum-phase",
        {"title": "Enum", "ordinal": 1, "effort": EFFORT, "weight": "light"},
    )
    bad_result = cli(
        "create",
        "--type",
        "tuner:check-run",
        "--subject",
        "bad-result",
        "--payload",
        json.dumps(
            {
                "phase": "p",
                "criterion_id": "R1",
                "revision": "dirty",
                "result": "tdd",
                "effort": EFFORT,
                "method": "check",
                "signed_by": "",
            }
        ),
    )
    assert bad_result.returncode != 0
    bad_method = cli(
        "create",
        "--type",
        "tuner:check-run",
        "--subject",
        "bad-method",
        "--payload",
        json.dumps(
            {
                "phase": "p",
                "criterion_id": "R1",
                "revision": "dirty",
                "result": "pass",
                "effort": EFFORT,
                "method": "pytest",
                "signed_by": "",
            }
        ),
    )
    assert bad_method.returncode != 0


def test_retired_evidence_types_cannot_be_created(cli):
    for record_type in (
        "score:acceptance",
        "score:specification",
        "score:design",
        "score:decision",
        "conductor:assessment",
        "conductor:release",
        "conductor:integration-report",
    ):
        result = cli(
            "create",
            "--type",
            record_type,
            "--subject",
            "retired",
            "--payload",
            "{}",
        )
        assert result.returncode != 0, record_type
        assert "retired" in result.stdout + result.stderr


def test_light_phase_work_report_and_check_run_validate(cli, resolved_contract):
    defs = h.record_defs_by_id(resolved_contract)
    _create(
        cli,
        defs,
        "score:phase",
        "light-phase",
        {"title": "Light", "ordinal": 1, "effort": EFFORT, "weight": "light"},
    )
    _create(
        cli,
        defs,
        "score:work-item",
        "light-task",
        {
            "title": "Light task",
            "phase": "light-phase",
            "kind": "deliver",
            "assignee": "",
            "effort": EFFORT,
            "requirements": ["R1"],
        },
    )
    _create(
        cli,
        defs,
        "conductor:execution-report",
        "light-task",
        {
            "work_item": "light-task",
            "result": "pass",
            "verdict": "pass",
            "revision": "deadbeef",
            "effort": EFFORT,
        },
    )
    _create(
        cli,
        defs,
        "tuner:check-run",
        "light-check",
        {
            "criterion_id": "R1",
            "revision": "deadbeef",
            "result": "pass",
            "effort": EFFORT,
            "phase": "light-phase",
            "method": "check",
            "signed_by": "",
        },
    )
    _assert_valid(cli)
