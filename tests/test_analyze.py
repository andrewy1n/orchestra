"""Oracle tests for analyze checks, driven through `orchestra analyze`."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from subprocess import CompletedProcess

import helpers as h
from conftest import REPO_ROOT

ORCHESTRA_CMD = [sys.executable, "-m", "orchestra.cli"]
SLUG = "analyze-phase"
EFFORT = "analyze-effort"
Cli = Callable[..., CompletedProcess[str]]

PHASE_BODY = "## Problem\n\np\n\n## Approach\n\na\n\n## Exit criteria\n\ne"


def _orchestra_env() -> dict[str, str]:
    env = dict(os.environ)
    paths = [str(REPO_ROOT)]
    if env.get("PYTHONPATH"):
        paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(dict.fromkeys(paths))
    return env


def run_orchestra(store: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [*ORCHESTRA_CMD, *args],
        capture_output=True,
        text=True,
        cwd=str(store),
        env=_orchestra_env(),
    )


def run_analyze(store: Path, *args: str, slug: str = SLUG) -> subprocess.CompletedProcess[str]:
    return run_orchestra(store, "analyze", slug, *args)


def analyze_json(store: Path, *args: str, slug: str = SLUG) -> tuple[int, dict[str, object]]:
    result = run_analyze(store, "--json", *args, slug=slug)
    assert result.stdout.strip(), result.stdout + result.stderr
    loaded = json.loads(result.stdout)
    assert isinstance(loaded, dict)
    return result.returncode, loaded


def findings(report: Mapping[str, object]) -> list[Mapping[str, object]]:
    raw = report["findings"]
    assert isinstance(raw, list)
    items: list[Mapping[str, object]] = []
    for finding in raw:
        assert isinstance(finding, dict)
        items.append(finding)
    return items


def codes(report: Mapping[str, object], severity: str | None = None) -> set[str]:
    findings = report["findings"]
    assert isinstance(findings, list)
    found: set[str] = set()
    for finding in findings:
        assert isinstance(finding, dict)
        if severity is None or finding["severity"] == severity:
            code = finding["code"]
            assert isinstance(code, str)
            found.add(code)
    return found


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
    code, report = analyze_json(store)
    assert code == 1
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
    code, report = analyze_json(store)
    assert code == 1
    assert "light-requirements-invalid" in codes(report, "error")


def test_requirement_without_work_item_is_error(store, cli, resolved_contract):
    seed_phase(cli, resolved_contract, item_ids=("R1",))
    code, report = analyze_json(store)
    assert code == 1
    assert codes(report, "error") == {"requirement-no-work-item"}
    assert any("R2" in json.dumps(finding) for finding in findings(report))


def test_withdrawn_work_item_does_not_carry_requirement(store, cli, resolved_contract):
    items = seed_phase(cli, resolved_contract)
    withdraw(cli, items["R2"])
    code, report = analyze_json(store)
    assert code == 1
    assert codes(report, "error") == {"requirement-no-work-item"}


def test_light_requirement_without_acceptance_is_not_an_error(store, cli, resolved_contract):
    seed_phase(cli, resolved_contract)
    code, report = analyze_json(store)
    assert code == 0, report
    assert "requirement-no-acceptance" not in codes(report)


def test_work_item_with_unlisted_requirement_is_error(store, cli, resolved_contract):
    seed_phase(cli, resolved_contract, item_ids=("R1", "R2", "R9"))
    code, report = analyze_json(store)
    assert code == 1
    assert codes(report, "error") == {"work-item-unknown-requirement"}
    assert any("R9" in json.dumps(finding) for finding in findings(report))


def test_withdrawn_work_item_with_unlisted_requirement_is_ignored(store, cli, resolved_contract):
    items = seed_phase(cli, resolved_contract, item_ids=("R1", "R2", "R9"))
    withdraw(cli, items["R9"])
    code, report = analyze_json(store)
    assert code == 0, report
    assert report["findings"] == []


def test_clarification_marker_in_phase_body_is_error(store, cli, resolved_contract):
    seed_phase(
        cli,
        resolved_contract,
        texts={"R1": "Behave as stated [NEEDS CLARIFICATION: which format?]"},
    )
    code, report = analyze_json(store)
    assert code == 1
    assert codes(report, "error") == {"clarification-marker"}


def test_compound_requirement_with_and_is_warning_only(store, cli, resolved_contract):
    seed_phase(cli, resolved_contract, texts={"R1": "Read the file and write the report"})
    code, report = analyze_json(store)
    assert code == 0, report
    assert codes(report, "warning") == {"compound-requirement"}
    assert codes(report, "error") == set()


def test_compound_requirement_with_semicolon_is_warning_only(store, cli, resolved_contract):
    seed_phase(cli, resolved_contract, texts={"R2": "Read the file; write the report"})
    code, report = analyze_json(store)
    assert code == 0, report
    assert codes(report, "warning") == {"compound-requirement"}


def test_warning_is_printed_in_text_output(store, cli, resolved_contract):
    seed_phase(cli, resolved_contract, texts={"R1": "Read the file and write the report"})
    result = run_analyze(store)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "compound-requirement" in result.stdout


def test_close_stage_without_acceptances_has_no_check_run_error(store, cli, resolved_contract):
    seed_phase(cli, resolved_contract)
    code, report = analyze_json(store, "--stage", "close")
    assert code == 0, report
    assert "acceptance-no-check-run" not in codes(report)
    assert "acceptance-not-passing" not in codes(report)


def test_clarification_marker_in_code_span_is_not_a_finding(store, cli, resolved_contract):
    seed_phase(
        cli,
        resolved_contract,
        texts={"R1": "The marker is written `[NEEDS CLARIFICATION: <question>]` in bodies"},
    )
    code, report = analyze_json(store)
    assert code == 0, report
    assert report["findings"] == []


def test_marker_outside_code_span_on_same_line_is_still_a_finding(store, cli, resolved_contract):
    seed_phase(
        cli,
        resolved_contract,
        texts={"R1": "Written `[NEEDS CLARIFICATION: a]` here and [NEEDS CLARIFICATION: b] there"},
    )
    code, report = analyze_json(store)
    assert code == 1
    assert codes(report, "error") == {"clarification-marker"}
