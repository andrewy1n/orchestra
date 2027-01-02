"""Structured proof summary, change map, audit, and human-first pull request bodies."""

from __future__ import annotations

import json
from pathlib import Path

from test_gate_and_draft_land import (
    EFFORT,
    PHASE,
    POLICY,
    _commit,
    _seed_blueprint_phase,
)

from orchestra.canon.project import Project
from orchestra.conductor.landing.landing import pull_request_body
from orchestra.conductor.landing.proof_summary import ChangeArea, proof_summary
from orchestra.conductor.verification.review.reviewer import (
    ReviewerFinding,
    render_reviewer_output,
)
from orchestra.score.planning.phase import Phase, read_phase
from orchestra.tools import Git

TRUST_POLICY = (
    POLICY
    + """
[verification.trust_surface]
paths = ["src/app.py"]

[checks.meta-test-churn]
kind = "static"
dimension = "meta"
fidelity = "static"
disposition = "surface"
plugin = "meta-test-churn"

[checks.meta-trust-surface]
kind = "static"
dimension = "meta"
fidelity = "static"
disposition = "block"
plugin = "meta-trust-surface"

[levels.meta]
trigger = "phase-verify"
budget = 60
checks = ["meta-test-churn", "meta-trust-surface"]
"""
)
CHURN_BODY = json.dumps(
    {
        "plugin": "meta-test-churn",
        "summary": "2 deleted test(s), 1 new skip(s)",
        "deleted_tests": ["tests/test_a.py::test_one", "tests/test_a.py::test_two"],
        "new_skips": ["tests/test_b.py:9"],
        "no_assert_tests": [],
    }
)
PACKET = (
    "## Summary\n\nReady.\n\n"
    "## Verified (Block)\n\n- tests: pass\n\n"
    "## Surface (Human Eyes)\n\n- **Trust surface modified:** src/app.py\n\n"
    "## Advisory\n\n- `check:lint` not-run\n\n"
    "## External comments\n\n- https://example.test/1 — fix\n\n"
    "## Diff\n\n1 file\n"
)
CLEAN_PACKET = (
    "## Summary\n\nReady.\n\n"
    "## Verified (Block)\n\n- tests: pass\n\n"
    "## Surface (Human Eyes)\n\nNone — trust surface untouched, all obligations backed.\n\n"
    "## Advisory\n\nNone.\n\n"
    "## Diff\n\n1 file\n"
)


def _phase(project: Project) -> Phase:
    return read_phase(project.resolve("score:phase", PHASE))


def _review_body(*, interfaces: str, judgment: bool = False) -> str:
    findings: list[ReviewerFinding] = []
    if judgment:
        findings.append(
            ReviewerFinding(
                task=PHASE,
                kind="design",
                expected="Keep the gate small",
                observed="The helper grew a second policy path",
                severity="judgment",
                blocking=False,
                locations=["src/app.py:1"],
            )
        )
    return render_reviewer_output(
        {
            "verdict": "PASS",
            "findings": findings,
            "integration": {
                "interfaces": interfaces,
                "assumptions": "Callers keep the recorded head.",
                "invariants": "Proof packets stay unchanged.",
                "conflicts": "",
            },
            "demoted": [],
        }
    )


def _record_review(project: Project, head: str, body: str) -> None:
    project.create(
        record_type="tuner:check-run",
        subject=f"{PHASE}-review-2",
        payload={
            "phase": PHASE,
            "criterion_id": f"{PHASE}-review",
            "check": "review",
            "revision": head,
            "result": "pass",
            "effort": EFFORT,
            "method": "review",
            "signed_by": "",
            "evidence_kind": "review",
        },
        body=body,
    )


def _meta_run(project: Project, check_id: str, head: str, result: str, body: str) -> None:
    project.create(
        record_type="tuner:check-run",
        subject=f"{PHASE}-{check_id}",
        payload={
            "phase": PHASE,
            "criterion_id": f"{PHASE}-{check_id}",
            "check": check_id,
            "revision": head,
            "result": result,
            "effort": EFFORT,
            "method": "check",
            "signed_by": "",
            "runner": "orchestra",
        },
        body=body,
    )


def test_proof_summary_names_the_cause_when_git_cannot_list_changed_files(
    tmp_path: Path,
) -> None:
    project, _root, worktree, head = _seed_blueprint_phase(tmp_path)

    summary = proof_summary(
        project.records(),
        _phase(project),
        worktree=worktree,
        head=head,
        base="not-a-valid-base",
        store=project.project_root,
    )

    notices = [item.summary for item in summary.attention if item.tag == "Notice"]
    assert any(text.startswith("Changed paths unavailable: ") for text in notices)


def test_proof_summary_extracts_attention_change_map_and_audit(tmp_path: Path) -> None:
    project, _root, worktree, head = _seed_blueprint_phase(tmp_path, policy=TRUST_POLICY)
    _meta_run(project, "meta-test-churn", head, "fail", CHURN_BODY)
    _meta_run(
        project,
        "meta-trust-surface",
        head,
        "fail",
        json.dumps(
            {"summary": "1 unruled suppression(s)", "unruled_suppressions": ["src/app.py:1"]}
        ),
    )
    _record_review(
        project,
        head,
        _review_body(interfaces="The gate still reads src/app.py.", judgment=True),
    )

    summary = proof_summary(
        project.records(),
        _phase(project),
        worktree=worktree,
        head=head,
        base="main",
        deviations=("Kept the legacy signature.",),
        store=project.project_root,
    )

    tags = [item.tag for item in summary.attention]
    assert "Test churn" in tags
    assert "Trust surface" in tags
    assert "Deviation" in tags
    assert "Meta gap" in tags
    assert "Judgment" in tags
    churn = next(item for item in summary.attention if item.tag == "Test churn")
    assert churn.tone == "warn"
    assert any("tests/test_a.py::test_one" in line for line in churn.details)
    trust = next(item for item in summary.attention if item.tag == "Trust surface")
    assert "src/app.py" in trust.details
    assert any(
        line.startswith(("+", "-", "@@", "diff")) or "app.py" in line for line in trust.details
    )
    deviation = next(item for item in summary.attention if item.tag == "Deviation")
    assert "Kept the legacy signature." in deviation.details
    judgment = next(item for item in summary.attention if item.tag == "Judgment")
    assert "The helper grew a second policy path" in judgment.details
    assert "src/app.py:1" in judgment.details
    meta = next(item for item in summary.attention if item.tag == "Meta gap")
    assert meta.tone == "bad"
    assert summary.change_map
    assert any("src/app.py" in area.files or area.files for area in summary.change_map)
    assert summary.audit.head == head
    assert summary.audit.base == "main"
    assert summary.audit.total >= 1
    assert summary.audit.receipts
    assert summary.audit.review_verdict == "PASS"


def test_proof_summary_change_map_matches_interfaces_and_falls_back_without_review(
    tmp_path: Path,
) -> None:
    project, _root, worktree, head = _seed_blueprint_phase(tmp_path, review_pass=False)
    _commit(worktree, "docs/review.md", "notes\n", "docs")
    head = Git(worktree).head()
    _record_review(
        project,
        head,
        _review_body(interfaces="Review docs/review.md before landing. Unrelated sentence."),
    )
    matched = proof_summary(
        project.records(),
        _phase(project),
        worktree=worktree,
        head=head,
        base="main",
        store=project.project_root,
    )
    docs = next(
        area for area in matched.change_map if "docs" in area.name or "review.md" in area.files
    )
    assert "docs/review.md" in docs.summary

    (tmp_path / "bare").mkdir()
    bare, _root, bare_tree, bare_head = _seed_blueprint_phase(tmp_path / "bare", review_pass=False)
    fallback = proof_summary(
        bare.records(),
        _phase(bare),
        worktree=bare_tree,
        head=bare_head,
        base="main",
        store=bare.project_root,
    )
    assert fallback.change_map
    assert all("changed in" in area.summary for area in fallback.change_map)
    assert fallback.attention == ()


def test_proof_summary_handles_unavailable_plan_and_missing_worktree(tmp_path: Path) -> None:
    project, _root, worktree, head = _seed_blueprint_phase(tmp_path)
    missing = proof_summary(
        project.records(),
        _phase(project),
        worktree=worktree / "missing",
        head=head,
        base="main",
        changed_paths=("src/app.py", "tests/test_gate.py"),
        store=project.project_root,
    )
    assert any(item.tag == "Notice" for item in missing.attention)
    assert missing.change_map
    assert missing.audit.head == head
    assert missing.audit.receipts

    unavailable = proof_summary(
        project.records(),
        _phase(project),
        worktree=worktree,
        head=head,
        base="not-a-valid-base",
        changed_paths=("src/app.py",),
        store=project.project_root,
    )
    assert any(item.tag == "Notice" for item in unavailable.attention)
    assert unavailable.change_map[0].files[0] == "src/app.py" or any(
        "src/app.py" in area.files for area in unavailable.change_map
    )


def test_pull_request_body_collapses_gate_receipt_and_surfaces_attention() -> None:
    change_map = (ChangeArea("src", "1 file changed in src", ("src/app.py",)),)
    body = pull_request_body(
        {"problem": "Ship the gate."},
        PACKET,
        change_map=change_map,
        contract_deviations=("Kept the legacy signature.",),
        blocker_section="Need a decision.",
        visual_section="## Visual report\n\nSee the screens.",
        stabilize_log="- Round 1",
    )

    assert body.index("## What changed") < body.index("## Proof packet")
    assert "### src" in body
    assert "`src/app.py`" in body
    assert "### Surface (Human Eyes)" in body
    assert "Trust surface modified" in body
    surface_at = body.index("### Surface (Human Eyes)")
    details_at = body.index("<details><summary>Gate receipt...</summary>")
    assert surface_at < details_at
    assert "### Verified (Block)" in body[details_at:]
    assert "### Advisory" in body[details_at:]
    assert "## External comments" in body
    assert body.index("## External comments") > body.index("</details>")
    assert "## Contract Deviations" in body
    assert "## Blockers & Options" in body
    assert "## Visual report" in body
    assert "## Stabilize Log" in body
    assert "## Diff" not in body
    assert "1 file" not in body.split("## Proof packet", 1)[1]

    clean = pull_request_body({}, CLEAN_PACKET)
    assert "### Surface (Human Eyes)" not in clean
    assert "### Advisory" not in clean
    assert "<details><summary>Gate receipt...</summary>" in clean
    assert "### Verified (Block)" in clean

    historical = pull_request_body({}, "## Notes\n\nOlder packet.\n\n## Diff\n\nstat\n")
    assert "### Notes" in historical
    assert "<details>" not in historical
