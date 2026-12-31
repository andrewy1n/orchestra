"""Phase-end reviewer: brief, parent writes, fix routing, gate, integration."""

from __future__ import annotations

import json
import sys

import pytest
from conftest import REPO_ROOT

from orchestra.canon.types import JsonValue

sys.path.insert(0, str(REPO_ROOT))

from orchestra.conductor.verification.review.reviewer import (
    ReviewFormatError,
    build_finding_payload,
    build_review_check_run_payload,
    build_reviewer_brief,
    grade_reviewer_inputs,
    integration_report_body,
    is_fixable_finding_kind,
    parse_reviewer_output,
    route_review_findings,
    should_rerun_reviewer,
    validate_reviewer_output,
    verdict_to_result,
)

STATUS_TABS_FIXTURE = REPO_ROOT / "tests" / "fixtures" / "status_tabs_spec_gap.json"


def _finding_mapping(finding: object) -> dict[str, JsonValue]:
    if not isinstance(finding, dict):
        raise AssertionError("reviewer finding must be a mapping")
    return {
        key: value
        for key, value in finding.items()
        if isinstance(key, str)
        and isinstance(value, (str, int, float, bool, type(None), list, dict))
    }


SKILL = REPO_ROOT / "skills" / "execute" / "SKILL.md"

# Unique markers so exclusion asserts cannot false-pass on incidental text.
MARKER_EXEC = "UNIQUE_EXEC_REPORT_BODY_xyz789"
MARKER_CHECK = "UNIQUE_CHECK_RUN_OUTPUT_xyz789"
MARKER_ASSESS = "UNIQUE_ASSESSMENT_REASON_xyz789"
MARKER_ASSIGN = "UNIQUE_ASSIGNMENT_NOTES_xyz789"
MARKER_TASK = "Implement the status tabs per description"
MARKER_ACCEPT = "Tabs render Active and Done filters"
MARKER_REQ = "R2 reviewer receives only task descriptions"
MARKER_INVARIANT = "Reviewer writes no store records"
MARKER_DIFF = "diff --git a/dashboard/app.py b/dashboard/app.py"

SAMPLE_PASS = """
verdict: PASS
findings: []
integration:
  interfaces: tabs wired to model filters
  assumptions: Active/Done labels match design
  invariants: reviewer writes no store records — ok
  conflicts:
"""

SAMPLE_NEEDS_WORK = """
verdict: NEEDS_WORK
findings:
  - task: status-tabs
    kind: spec-gap
    expected: Description lists Active, Done, and Archived tabs
    observed: Acceptance and diff only cover Active and Done
    severity: major
  - task: status-tabs
    kind: behavior-bug
    expected: Done filter hides Active rows
    observed: Done filter no-ops
    severity: major
  - task: phase
    kind: invariant-violation
    expected: Single writer remains the parent
    observed: Judgment call on whether docs imply dual writers
    severity: judgment
    blocking: true
    requirement: Single writer remains the parent
    locations: orchestra/conductor/verification/review/reviewer.py:1
integration:
  interfaces: partial tab wiring
  assumptions: labels match design
  invariants: single-writer unclear
  conflicts: Archived promised but not delivered
"""


def test_reviewer_brief_excludes_execution_report_check_run_and_assessment():
    records = [
        {
            "record_type": "score:work-item",
            "subject": "status-tabs",
            "title": "status-tabs",
            "body": (
                f"## Description\n\n{MARKER_TASK}\n\n## Approach\n\nShip Active and Done tabs."
            ),
        },
        {
            "record_type": "score:acceptance",
            "subject": "status-tabs",
            "title": "status-tabs",
            "body": f"**criterion**: {MARKER_ACCEPT}",
            "criterion": MARKER_ACCEPT,
        },
        {
            "record_type": "score:specification",
            "subject": "phase-reviewer",
            "title": "phase-reviewer specification",
            "body": f"## Requirements\n\nR2: {MARKER_REQ}",
        },
        {
            "record_type": "score:design",
            "subject": "phase-reviewer",
            "title": "invariants",
            "body": f"## Invariants\n\n- {MARKER_INVARIANT}",
        },
        {
            "record_type": "conductor:execution-report",
            "subject": "status-tabs",
            "title": "status-tabs",
            "body": MARKER_EXEC,
        },
        {
            "record_type": "tuner:check-run",
            "subject": "status-tabs",
            "title": "status-tabs",
            "body": MARKER_CHECK,
            "result": "pass",
        },
        {
            "record_type": "conductor:assessment",
            "subject": "status-tabs",
            "title": "status-tabs",
            "body": MARKER_ASSESS,
        },
        {
            "record_type": "conductor:assignment",
            "subject": "status-tabs",
            "title": "status-tabs",
            "body": MARKER_ASSIGN,
        },
    ]

    brief = build_reviewer_brief(
        records=records,
        phase_diff=MARKER_DIFF + "\n+tabs",
        base="main",
        phase_head="abc1234",
    )

    assert MARKER_TASK in brief
    assert MARKER_ACCEPT in brief
    assert MARKER_REQ in brief
    assert MARKER_INVARIANT in brief
    assert MARKER_DIFF in brief
    assert "main..abc1234" in brief or "git diff main..abc1234" in brief

    for marker in (MARKER_EXEC, MARKER_CHECK, MARKER_ASSESS, MARKER_ASSIGN):
        assert marker not in brief, f"excluded content leaked into brief: {marker}"

    lowered = brief.lower()
    for kind in ("execution-report", "check-run", "assessment", "assignment"):
        assert f"## {kind}" not in lowered
        assert f"### {kind}" not in lowered


def test_reviewer_brief_can_filter_records_to_one_phase():
    records = [
        {
            "record_type": "score:work-item",
            "subject": "package-plugins-task",
            "title": "Package plugin task",
            "body": "PLUGIN_PHASE_MARKER",
            "payload": {"phase": "package-plugins"},
        },
        {
            "record_type": "score:work-item",
            "subject": "other-task",
            "title": "Other task",
            "body": "OTHER_PHASE_MARKER",
            "payload": {"phase": "other-phase"},
        },
    ]

    brief = build_reviewer_brief(
        records=records,
        phase_diff="phase diff",
        phase="package-plugins",
        base="main",
    )

    assert "PLUGIN_PHASE_MARKER" in brief
    assert "OTHER_PHASE_MARKER" not in brief


def test_parent_write_review_check_run_and_findings():
    parsed = parse_reviewer_output(SAMPLE_NEEDS_WORK)
    assert parsed["verdict"] == "NEEDS_WORK"
    assert verdict_to_result(parsed["verdict"]) == "fail"
    assert verdict_to_result("PASS") == "pass"

    check = build_review_check_run_payload(
        criterion_id="rec-phase-review-accept",
        phase_head="abc1234deadbeef",
        effort="workflow-loop",
        phase="align-deliver-close-skills",
        verdict=parsed["verdict"],
    )
    assert check["method"] == "review"
    assert check["evidence_kind"] == "review"
    assert check["revision"] == "abc1234deadbeef"
    assert check["result"] == "fail"
    assert check["effort"] == "workflow-loop"
    assert check["phase"] == "align-deliver-close-skills"
    assert check["signed_by"] == ""

    pass_check = build_review_check_run_payload(
        criterion_id="rec-phase-review-accept",
        phase_head="abc1234deadbeef",
        effort="workflow-loop",
        phase="align-deliver-close-skills",
        verdict="PASS",
    )
    assert pass_check["result"] == "pass"

    findings = parsed["findings"]
    assert len(findings) == 3
    routed = route_review_findings(
        [_finding_mapping(finding) for finding in findings],
        fix_budget_remaining=3,
        reviewer_rerun_used=False,
    )
    payloads = []
    for finding, create_fix in zip(findings, routed.create_fix_flags, strict=False):
        payloads.append(
            build_finding_payload(
                _finding_mapping(finding),
                effort="workflow-loop",
                phase_slug="workflow-skills-playbooks",
                fix_task_created=create_fix,
            )
        )
    assert payloads[0]["needs"] == "none"  # fixable + budget → fix task
    assert payloads[1]["needs"] == "none"
    assert payloads[2]["needs"] == "human"  # judgment
    assert all(p["effort"] == "workflow-loop" for p in payloads)
    assert all("claim" in p and "basis" in p for p in payloads)


def test_review_check_result_maps_verdict():
    assert verdict_to_result("PASS") == "pass"
    assert verdict_to_result("NEEDS_WORK") == "fail"
    assert verdict_to_result("needs_work") == "fail"


def test_fix_task_routing_for_fixable_needs_work():
    assert is_fixable_finding_kind("spec-gap")
    assert is_fixable_finding_kind("behavior-bug")
    assert is_fixable_finding_kind("missing-test")
    assert is_fixable_finding_kind("invariant-violation")
    assert not is_fixable_finding_kind("unknown")

    findings = parse_reviewer_output(SAMPLE_NEEDS_WORK)["findings"]
    routed = route_review_findings(
        [_finding_mapping(finding) for finding in findings],
        fix_budget_remaining=2,
        reviewer_rerun_used=False,
    )
    assert routed.create_fix_flags == [True, True, False]
    assert routed.fix_subjects[0].startswith("fix-")
    assert routed.escalate is False
    assert routed.reopen_done is False
    assert should_rerun_reviewer(
        fix_tasks_created=sum(routed.create_fix_flags),
        reviewer_rerun_used=False,
    )


def test_rerun_reviewer_once_after_fixes():
    assert should_rerun_reviewer(fix_tasks_created=1, reviewer_rerun_used=False) is True
    assert should_rerun_reviewer(fix_tasks_created=1, reviewer_rerun_used=True) is False
    assert should_rerun_reviewer(fix_tasks_created=0, reviewer_rerun_used=False) is False


def test_budget_exhaustion_escalates_without_reopening_done():
    findings = [
        {
            "task": "a",
            "kind": "spec-gap",
            "expected": "x",
            "observed": "y",
            "severity": "major",
        },
        {
            "task": "b",
            "kind": "behavior-bug",
            "expected": "x",
            "observed": "y",
            "severity": "major",
        },
    ]
    routed = route_review_findings(
        findings,
        fix_budget_remaining=0,
        reviewer_rerun_used=False,
    )
    assert routed.create_fix_flags == [False, False]
    assert routed.escalate is True
    assert routed.reopen_done is False


def test_integration_report_body_from_reviewer_section():
    parsed = parse_reviewer_output(SAMPLE_NEEDS_WORK)
    integration = parsed["integration"]
    body = integration_report_body(
        {
            "interfaces": integration["interfaces"],
            "assumptions": integration["assumptions"],
            "invariants": integration["invariants"],
            "conflicts": integration["conflicts"],
        }
    )
    assert "## Interfaces" in body
    assert "partial tab wiring" in body
    assert "## Assumptions" in body
    assert "## Invariants" in body
    assert "## Conflicts" in body
    assert "Archived promised" in body


def test_status_tabs_fixture_yields_needs_work_spec_gap():
    """Dogfood: description lists more UI than acceptance/diff → NEEDS_WORK / spec-gap."""
    fixture = json.loads(STATUS_TABS_FIXTURE.read_text())
    records = fixture["records"]
    phase_diff = fixture["phase_diff"]

    brief = build_reviewer_brief(
        records=records,
        phase_diff=phase_diff,
        base=fixture.get("base", "main"),
        phase_head=fixture.get("phase_head", "HEAD"),
    )
    assert "Active" in brief and "Done" in brief and "Archived" in brief
    assert "UNIQUE_EXEC_SHOULD_NOT_AFFECT_GRADE" not in brief

    graded = grade_reviewer_inputs(records=records, phase_diff=phase_diff)
    assert graded["verdict"] == "NEEDS_WORK"
    kinds = {f.get("kind") for f in graded["findings"]}
    assert "spec-gap" in kinds
    status_findings = [f for f in graded["findings"] if f.get("kind") == "spec-gap"]
    assert status_findings
    assert any(
        "Archived" in (f.get("expected") or "") or "Archived" in (f.get("observed") or "")
        for f in status_findings
    )


_BLOCK = (
    "verdict: PASS\nfindings: []\nintegration:\n  interfaces: i\n  assumptions: a\n"
    "  invariants: v\n  conflicts: none\n"
)


@pytest.mark.parametrize(
    "reply",
    [
        f"I read the diff.{_BLOCK}",
        f"Here is the block.\n```yaml\n{_BLOCK}```\nThat is all.",
        f"```\n{_BLOCK}```",
        _BLOCK.replace("PASS", "MAYBE") + "Again.\n" + _BLOCK,
        _BLOCK + "The line `verdict: NEEDS_WORK` is not a block.",
    ],
)
def test_the_last_complete_verdict_block_is_read(reply: str) -> None:
    parsed = validate_reviewer_output(reply)

    assert parsed["verdict"] == "PASS"
    assert parsed["integration"]["conflicts"] == "none"


def test_a_quoted_verdict_inside_a_finding_does_not_start_a_block() -> None:
    reply = SAMPLE_NEEDS_WORK.replace(
        "observed: Done filter no-ops", "observed: the log says verdict: PASS"
    ).replace("    severity: major\n", "    severity: major\n    blocking: false\n")

    assert len(validate_reviewer_output(reply)["findings"]) == 3


def test_field_checks_apply_to_the_last_block() -> None:
    with pytest.raises(ReviewFormatError, match="verdict: PASS or NEEDS_WORK"):
        validate_reviewer_output(_BLOCK + _BLOCK.replace("PASS", "MAYBE"))


def test_a_reply_without_a_complete_block_keeps_its_message() -> None:
    with pytest.raises(ReviewFormatError, match="exactly one integration: section"):
        validate_reviewer_output("verdict: PASS\nfindings: []\n")
