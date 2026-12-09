"""Oracle tests for the phase plan checks."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from subprocess import CompletedProcess

import helpers as h

from orchestra.canon.project import open_store
from orchestra.score.planning.analyze import Report, analyze_phase

SLUG = "analyze-phase"
EFFORT = "analyze-effort"
Cli = Callable[..., CompletedProcess[str]]

PHASE_BODY = "## Problem\n\np\n\n## Approach\n\na\n\n## Exit criteria\n\ne"


def analyze(store: Path) -> Report:
    return analyze_phase(open_store(store).records(), SLUG)


def codes(report: Report, severity: str | None = None) -> set[str]:
    return {f.code for f in report.findings if severity is None or f.severity == severity}


def _create(
    cli: Cli, record_type: str, subject: str, payload: Mapping[str, object], body: str
) -> dict[str, object]:
    result = cli(
        "create",
        "--type",
        record_type,
        "--subject",
        subject,
        "--payload",
        json.dumps(payload),
        "--body",
        body,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    record = json.loads(result.stdout)["record"]
    assert isinstance(record, dict)
    return record


def phase_body(ids: Sequence[str], texts: Mapping[str, str] | None = None) -> str:
    written = texts or {}
    lines = "\n".join(f"{item}: {written.get(item, 'Behave as stated')}" for item in ids)
    return (
        "## Problem\n\np\n\n"
        f"## Requirements\n\n{lines}\n\n"
        "## Approach\n\na\n\n"
        "## Exit criteria\n\ne"
    )


def seed_phase(
    cli: Cli,
    resolved_contract: object,
    *,
    ids: Sequence[str] = ("R1", "R2"),
    body_ids: Sequence[str] | None = None,
    item_ids: Sequence[str] | None = None,
    texts: Mapping[str, str] | None = None,
    weight: str = "light",
    slug: str = SLUG,
    body: str | None = None,
) -> dict[str, dict[str, object]]:
    listed = ids if body_ids is None else body_ids
    carried = ids if item_ids is None else item_ids
    assert isinstance(resolved_contract, dict)
    defs = h.record_defs_by_id(resolved_contract)
    h.create_generic_record(cli, defs, "score:effort", subject=EFFORT)
    _create(
        cli,
        "score:phase",
        slug,
        {"title": slug, "ordinal": 1, "effort": EFFORT, "weight": weight},
        body if body is not None else phase_body(listed, texts),
    )
    items: dict[str, dict[str, object]] = {}
    for rid in carried:
        items[rid] = _create(
            cli,
            "score:work-item",
            f"{slug}-wi-{rid.lower()}",
            {
                "title": f"item {rid}",
                "phase": slug,
                "kind": "deliver",
                "assignee": "agent",
                "effort": EFFORT,
                "requirements": [rid],
            },
            "## Description\n\nd",
        )
    return items


def withdraw(cli: Cli, record: Mapping[str, object]) -> None:
    result = cli(
        "update",
        "--type",
        "score:work-item",
        "--id",
        str(record["id"]),
        "--transition",
        "withdrawn",
        "--expected-revision",
        str(record["revision"]),
    )
    assert result.returncode == 0, result.stdout + result.stderr


def add_check_run(
    store: Path,
    cli: Cli,
    requirement: str,
    result: str,
    *,
    earlier: bool = False,
    phase: str | None = SLUG,
) -> dict[str, object]:
    payload = {
        "criterion_id": requirement,
        "revision": "deadbeef",
        "result": result,
        "effort": EFFORT,
        "method": "check",
        "signed_by": "",
    }
    if phase is not None:
        payload["phase"] = phase
    subject = f"{SLUG}-{requirement.lower()}-{result}-{int(earlier)}"
    if earlier:
        record = h.run_cli_48h_ago(
            store,
            "create",
            "--type",
            "tuner:check-run",
            "--subject",
            subject,
            "--payload",
            json.dumps(payload),
        )
        assert isinstance(record, dict)
        return record
    return _create(cli, "tuner:check-run", subject, payload, "")


def test_full_phase_without_active_specification_refuses_analysis(store, cli, resolved_contract):
    seed_phase(cli, resolved_contract, weight="full", item_ids=(), body=PHASE_BODY)
    report = analyze(store)
    assert not report.ok
    assert codes(report, "error") == {"active-specification-required"}


def test_specification_design_and_acceptance_cannot_be_created(cli):
    for record_type in ("score:specification", "score:design", "score:acceptance"):
        result = cli(
            "create",
            "--type",
            record_type,
            "--subject",
            "retired",
            "--payload",
            "{}",
        )
        assert result.returncode != 0
        assert "retired" in result.stdout + result.stderr


def test_light_phase_without_requirements_is_invalid(store, cli, resolved_contract):
    seed_phase(cli, resolved_contract, item_ids=(), body=PHASE_BODY)
    report = analyze(store)
    assert not report.ok
    assert "light-requirements-invalid" in codes(report, "error")


def test_requirement_without_work_item_is_error(store, cli, resolved_contract):
    seed_phase(cli, resolved_contract, item_ids=("R1",))
    report = analyze(store)
    assert not report.ok
    assert codes(report, "error") == {"requirement-no-work-item"}
    assert any("R2" in finding.message for finding in report.findings)


def test_withdrawn_work_item_does_not_carry_requirement(store, cli, resolved_contract):
    items = seed_phase(cli, resolved_contract)
    withdraw(cli, items["R2"])
    report = analyze(store)
    assert not report.ok
    assert codes(report, "error") == {"requirement-no-work-item"}


def test_light_requirement_without_acceptance_is_not_an_error(store, cli, resolved_contract):
    seed_phase(cli, resolved_contract)
    report = analyze(store)
    assert report.ok, report.findings
    assert "requirement-no-acceptance" not in codes(report)


def test_work_item_with_unlisted_requirement_is_error(store, cli, resolved_contract):
    seed_phase(cli, resolved_contract, item_ids=("R1", "R2", "R9"))
    report = analyze(store)
    assert not report.ok
    assert codes(report, "error") == {"work-item-unknown-requirement"}
    assert any("R9" in finding.message for finding in report.findings)


def test_withdrawn_work_item_with_unlisted_requirement_is_ignored(store, cli, resolved_contract):
    items = seed_phase(cli, resolved_contract, item_ids=("R1", "R2", "R9"))
    withdraw(cli, items["R9"])
    report = analyze(store)
    assert report.ok, report.findings
    assert report.findings == []


def test_clarification_marker_in_phase_body_is_error(store, cli, resolved_contract):
    seed_phase(
        cli,
        resolved_contract,
        texts={"R1": "Behave as stated [NEEDS CLARIFICATION: which format?]"},
    )
    report = analyze(store)
    assert not report.ok
    assert codes(report, "error") == {"clarification-marker"}


def test_compound_requirement_with_and_is_warning_only(store, cli, resolved_contract):
    seed_phase(cli, resolved_contract, texts={"R1": "Read the file and write the report"})
    report = analyze(store)
    assert report.ok, report.findings
    assert codes(report, "warning") == {"compound-requirement"}
    assert codes(report, "error") == set()


def test_compound_requirement_with_semicolon_is_warning_only(store, cli, resolved_contract):
    seed_phase(cli, resolved_contract, texts={"R2": "Read the file; write the report"})
    report = analyze(store)
    assert report.ok, report.findings
    assert codes(report, "warning") == {"compound-requirement"}


def test_clarification_marker_in_code_span_is_not_a_finding(store, cli, resolved_contract):
    seed_phase(
        cli,
        resolved_contract,
        texts={"R1": "The marker is written `[NEEDS CLARIFICATION: <question>]` in bodies"},
    )
    report = analyze(store)
    assert report.ok, report.findings
    assert report.findings == []


def test_marker_outside_code_span_on_same_line_is_still_a_finding(store, cli, resolved_contract):
    seed_phase(
        cli,
        resolved_contract,
        texts={"R1": "Written `[NEEDS CLARIFICATION: a]` here and [NEEDS CLARIFICATION: b] there"},
    )
    report = analyze(store)
    assert not report.ok
    assert codes(report, "error") == {"clarification-marker"}
