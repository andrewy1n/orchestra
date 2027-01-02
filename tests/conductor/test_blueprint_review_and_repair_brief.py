"""Blueprint-backed reviewer briefs and lane repair briefs."""

from __future__ import annotations

import base64
import json
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort

from orchestra.canon.content import content_digest
from orchestra.canon.project import Project, open_store
from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.verification.review import repair_brief
from orchestra.conductor.verification.review.repair_brief import (
    build_repair_brief,
    read_pinned_constraints,
)
from orchestra.conductor.verification.review.repeat_review import scoped_prior_review
from orchestra.conductor.verification.review.review_brief import build_review_brief
from orchestra.config.project_config import is_string_mapping, load_project_config, load_toml
from orchestra.score.planning.artifact_records import publish
from orchestra.score.planning.artifacts import compute_blueprint_contract_sha256
from orchestra.score.planning.blueprint import compute_contract_sha256
from orchestra.tools import Git
from tests.interfaces.interfaces_support import Result, invoke

PHASE = "stripe"
EFFORT = "payments"
ARTIFACT = ".orchestra/artifacts/stripe/note.md"
MISSING_ARTIFACT = ".orchestra/artifacts/stripe/missing.md"
ARTIFACT_TEXT = "PINNED-ARTIFACT-SENTINEL\nverbatim artifact line\n"
CONTRACT = """\
The gateway contract.

**R1:** LOCKED-R1-SENTINEL reject unsigned calls.
  Nested R1 detail.

**R2:** LOCKED-R2-UNRELATED show totals.
"""
IMPL_PLAN = "IMPL-PLAN-SENTINEL do not show this plan."
ARCH_COMPONENT = "ARCH-COMPONENT-SENTINEL own the payments gateway"
UNRELATED_COMPONENT = "UNRELATED-COMPONENT-SENTINEL own the dashboard"
STANDING_RULE = "STANDING-RULE-SENTINEL adapters only"
STANDING_BASIS = "STANDING-BASIS-SENTINEL isolation"
DIFF_LINE = "DIFF-LINE-SENTINEL"
EXEC_REPORT = "EXEC-REPORT-SENTINEL"
ASSESSMENT = "ASSESSMENT-SENTINEL"
ASSIGNMENT = "ASSIGNMENT-SENTINEL"
WORK_ITEM = "WORK-ITEM-SENTINEL"
FINDING_CLAIM = "FINDING-CLAIM-SENTINEL unsigned calls pass"
FINDING_BASIS = "FINDING-BASIS-SENTINEL the guard returns early"
CHECK_FAIL = "CHECK-RUN-FAIL-SENTINEL assertion"
PASS_CHECK = "PASS-CHECK-SENTINEL"
OTHER_FINDING = "OTHER-FINDING-SENTINEL"
UNRELATED_CHECK = "UNRELATED-CHECK-SENTINEL"
REPAIR_ONE = "REPAIR-ROUND-1-SENTINEL fixed the unsigned check."
REPAIR_TWO = "REPAIR-ROUND-2-SENTINEL rechecked the lane."
JSON_FINDING = "JSON-FINDING-SENTINEL"
JSON_CHECK = "JSON-CHECK-SENTINEL"
TEXT_FAILURE = "TEXT-FAILURE-SENTINEL\nnot json {broken"
TRUST_SURFACE_POLICY = (
    '[verify.unit]\nrunner = ["pytest", "{tests}", "--junitxml={report}"]\n\n'
    '[verification.trust_surface]\npaths = ["orchestra.toml", "config/*.toml"]\n'
)
PRIOR_FINDING = "PRIOR-REVIEW-NEEDS-WORK-SENTINEL"
PRIOR_REVIEW_BODY = (
    "verdict: NEEDS_WORK\nfindings:\n  - task: t\n    kind: wrong-behavior\n"
    f"    expected: e\n    observed: {PRIOR_FINDING}\n    severity: major\n"
    "    blocking: true\n    requirement: R1\n    trigger: t\n    consequence: c\n"
    "    locations: payments/gateway.py:1\n"
    "integration:\n  interfaces: i\n  assumptions: a\n  invariants: v\n  conflicts: c\n"
)
ARCH_REVIEW = "ARCH-REVIEW-SENTINEL"
DIFFERENT_FORMAT = "DIFFERENT-FORMAT-SENTINEL"


def _write(root: Path, relative: str, text: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _commit(root: Path, *paths: str, message: str) -> str:
    git = Git(root)
    git.text("add", *paths)
    git.text("commit", "-qm", message)
    return git.head()


def _approve(project: Project) -> None:
    phase = project.resolve("score:phase", PHASE)
    body = str(phase.get("body") or "")
    if "## Requirements" not in body:
        body = f"## Requirements\n\nR1: Preserve the contract.\n\n{body}"
    project.update(phase["id"], record_type="score:phase", payload={"weight": "light"}, body=body)


def _contract_sha256(root: Path, artifacts: list[str]) -> str:
    contents = {
        relative: (root / relative).read_bytes()
        for relative in artifacts
        if (root / relative).is_file()
    }
    return compute_contract_sha256(CONTRACT.strip(), contents)


def _blueprint(
    project: Project,
    *,
    artifacts: list[str],
    constraints: list[str],
    protected: list[str],
) -> None:
    create(
        project,
        "score:blueprint",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "domain": "api-data",
            "requirements": ["R1", "R2"],
            "artifacts": artifacts,
            "standing_constraints": constraints,
            "protected_paths": protected,
            "template_version": 1,
            "contract_sha256": _contract_sha256(project.project_root, artifacts),
        },
        f"## Contract\n\n{CONTRACT.strip()}\n\n## Implementation Plan\n\n{IMPL_PLAN}\n",
    )


def _noise(project: Project) -> None:
    create(
        project,
        "score:work-item",
        "gateway-task",
        {
            "title": "Gateway",
            "phase": PHASE,
            "assignee": "",
            "effort": EFFORT,
            "requirements": ["R1"],
        },
        f"## Description\n\n{WORK_ITEM}\n",
    )
    create(
        project,
        "conductor:execution-report",
        "gateway-task",
        {
            "work_item": "gateway-task",
            "result": "pass",
            "verdict": "pass",
            "revision": "rev-exec",
        },
        EXEC_REPORT,
    )
    create(
        project,
        "tuner:finding",
        "unsigned",
        {
            "claim": FINDING_CLAIM,
            "basis": FINDING_BASIS,
            "invalidated_when": "the guard rejects unsigned calls",
            "effort": EFFORT,
            "phase": PHASE,
            "needs": "human",
        },
        "## Evidence\n\nx\n\n## Consequence\n\ny\n\n## Follow-up\n\nz\n",
    )
    create(
        project,
        "score:phase",
        "other",
        {"title": "Other", "ordinal": 2, "effort": EFFORT},
    )
    create(
        project,
        "tuner:finding",
        "other-phase",
        {
            "claim": OTHER_FINDING,
            "basis": "elsewhere",
            "invalidated_when": "never",
            "effort": EFFORT,
            "phase": "other",
            "needs": "human",
        },
        "## Evidence\n\nx\n\n## Consequence\n\ny\n\n## Follow-up\n\nz\n",
    )
    create(
        project,
        "tuner:check-run",
        f"{PHASE}:unit",
        {
            "criterion_id": f"{PHASE}:unit",
            "revision": "rev-fail-1",
            "result": "fail",
            "effort": EFFORT,
            "phase": PHASE,
            "method": "check",
            "signed_by": "",
        },
        CHECK_FAIL,
    )
    create(
        project,
        "tuner:check-run",
        f"{PHASE}:ok",
        {
            "criterion_id": f"{PHASE}:ok",
            "revision": "rev-pass-1",
            "result": "pass",
            "effort": EFFORT,
            "phase": PHASE,
            "method": "check",
            "signed_by": "",
        },
        PASS_CHECK,
    )
    create(
        project,
        "tuner:check-run",
        "unrelated",
        {
            "criterion_id": "unrelated",
            "revision": "rev-other",
            "result": "fail",
            "effort": EFFORT,
            "phase": PHASE,
            "method": "check",
            "signed_by": "",
        },
        UNRELATED_CHECK,
    )
    for round_n, summary, outcome in (
        (2, REPAIR_TWO, "repaired"),
        (1, REPAIR_ONE, "partial"),
    ):
        create(
            project,
            "conductor:repair-pass",
            f"{PHASE}-repair-{round_n}",
            {
                "phase": PHASE,
                "effort": EFFORT,
                "round": round_n,
                "base_revision": f"base-round-{round_n}",
                "result_revision": f"result-round-{round_n}",
                "lanes": ["gateway-lane"],
                "commits": [f"commit-round-{round_n}"],
                "failure_fingerprints": [f"fp-round-{round_n}"],
                "addressed": ["R1"],
                "outcome": outcome,
            },
            f"## Summary\n\n{summary}\n",
        )


def _project(root: Path) -> Project:
    project = make_project(root)
    seed_effort(project, EFFORT, PHASE)
    return project


@pytest.fixture
def blueprint_phase(tmp_path: Path) -> tuple[Path, str, str]:
    project = _project(tmp_path)
    phase = project.resolve("score:phase", PHASE)
    body = str(phase.get("body") or "")
    project.update(
        phase["id"],
        body=f"{body.rstrip()}\n\n## Protected paths\nconfig/app.toml\nsrc/app.py\n",
    )
    _approve(project)
    project.create(
        record_type="composer:component",
        subject="gateway",
        payload={"area": "payments", "module_prefixes": ["payments"]},
        body=f"## Responsibility\n{ARCH_COMPONENT}\n",
    )
    project.create(
        record_type="composer:component",
        subject="dashboard",
        payload={"area": "dashboard", "module_prefixes": ["dashboard"]},
        body=f"## Responsibility\n{UNRELATED_COMPONENT}\n",
    )
    constraint = project.create(
        record_type="score:standing-constraint",
        subject="adapter-boundary",
        payload={
            "area": "payments",
            "rule": STANDING_RULE,
            "check": "scripts/check-adapters",
            "targets": ["gateway"],
        },
        body=f"## Basis\n{STANDING_BASIS}\n",
    )
    _write(tmp_path, ARTIFACT, ARTIFACT_TEXT)
    _blueprint(
        project,
        artifacts=[ARTIFACT],
        constraints=[constraint["id"]],
        protected=["config/app.toml", "src/app.py"],
    )
    _noise(project)
    (tmp_path / ".git" / "info" / "exclude").write_text(".canon/\n")
    git = Git(tmp_path)
    git.text("branch", "-M", "main")
    _write(tmp_path, "orchestra.toml", TRUST_SURFACE_POLICY)
    base = _commit(
        tmp_path,
        "orchestra.toml",
        ARTIFACT,
        message="Pin the trust surface policy and artifact",
    )
    git.text("switch", "-c", "phase")
    _write(tmp_path, "payments/gateway.py", f"{DIFF_LINE}\n")
    _write(tmp_path, "config/app.toml", "protected = true\n")
    head = _commit(tmp_path, "payments/gateway.py", "config/app.toml", message="Change the gateway")
    return tmp_path, base, head


@pytest.fixture
def missing_artifact(tmp_path: Path) -> Path:
    project = _project(tmp_path)
    _blueprint(project, artifacts=[MISSING_ARTIFACT], constraints=[], protected=[])
    return tmp_path


def _review(root: Path, base: str, head: str) -> Result:
    return invoke(
        "orchestra",
        ["review-brief", "--phase", PHASE, "--base", base, "--phase-head", head],
        root,
    )


def _repair(root: Path, *extra: str) -> Result:
    return invoke("orchestra", ["repair-brief", "--phase", PHASE, *extra], root)


def test_review_brief_for_blueprint_uses_locked_inputs_only(
    blueprint_phase: tuple[Path, str, str],
) -> None:
    root, base, head = blueprint_phase
    result = _review(root, base, head)
    assert result.code == 0, result.err
    brief = result.out
    contract_sha = _contract_sha256(root, [ARTIFACT])
    assert "# Reviewer brief" in brief
    assert (
        "Implementation Plan, execution reports, check-runs, assessments, and repair passes are excluded."
        in brief
    )
    assert (
        f"**phase**: {PHASE}; **domain**: api-data; **contract_sha256**: `{contract_sha}`" in brief
    )
    assert "LOCKED-R1-SENTINEL" in brief
    assert "LOCKED-R2-UNRELATED" in brief
    assert brief.index("## Verification Plan Summary") < brief.index("## Phase diff")
    summary = brief.split("## Verification Plan Summary", 1)[1].split("## Phase diff", 1)[0]
    assert "Mechanically proved at" in summary
    assert "Audit closely:" in summary
    assert f"### `{ARTIFACT}`" in brief
    assert ARTIFACT_TEXT.strip() in brief
    diff = brief.split("## Phase diff", 1)[1]
    assert "PINNED-ARTIFACT-SENTINEL" not in diff
    assert f"`git diff {base}..{head}`" in brief
    assert DIFF_LINE in diff
    assert "adapter-boundary" in brief
    assert STANDING_RULE in brief
    assert STANDING_BASIS in brief
    assert "scripts/check-adapters" in brief
    assert "## Architecture Context" in brief
    assert ARCH_COMPONENT in brief
    assert UNRELATED_COMPONENT not in brief
    trust_section = brief.split("## Trust-surface edits", 1)[1].split("## Phase diff", 1)[0]
    assert "- config/app.toml" in trust_section
    assert "Do **not** emit a `judgment` blocker" in trust_section
    for sentinel in (
        IMPL_PLAN,
        "## Implementation Plan",
        EXEC_REPORT,
        ASSESSMENT,
        ASSIGNMENT,
        WORK_ITEM,
        FINDING_CLAIM,
        CHECK_FAIL,
        REPAIR_ONE,
        REPAIR_TWO,
        "## Work items",
        "## Prior review",
    ):
        assert sentinel not in brief


def test_review_brief_reads_trust_surface_from_base_not_head(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    _approve(project)
    _blueprint(
        project,
        artifacts=[],
        constraints=[],
        protected=[],
    )
    (tmp_path / ".git" / "info" / "exclude").write_text(".canon/\n")
    git = Git(tmp_path)
    git.text("branch", "-M", "main")
    _write(tmp_path, "orchestra.toml", TRUST_SURFACE_POLICY)
    base = _commit(tmp_path, "orchestra.toml", message="Pin trust surface policy")
    git.text("switch", "-c", "phase")
    _write(tmp_path, "config/app.toml", "protected = true\n")
    # Even if HEAD removes config/*.toml from orchestra.toml, base's trust surface applies.
    _write(
        tmp_path,
        "orchestra.toml",
        '[verify.unit]\nrunner = ["pytest", "{tests}", "--junitxml={report}"]\n',
    )
    head = _commit(
        tmp_path,
        "config/app.toml",
        "orchestra.toml",
        message="Change config and narrow trust surface",
    )
    result = _review(tmp_path, base, head)
    assert result.code == 0, result.err
    trust_section = result.out.split("## Trust-surface edits", 1)[1].split("## Phase diff", 1)[0]
    assert "- config/app.toml" in trust_section
    assert "- orchestra.toml" in trust_section


def test_review_brief_fails_when_a_pinned_artifact_is_missing(missing_artifact: Path) -> None:
    result = _review(missing_artifact, "main", "HEAD")
    assert result.code == 2
    assert f"missing pinned artifact: {MISSING_ARTIFACT}" in result.err


def test_review_brief_fails_when_a_pinned_constraint_is_missing(tmp_path: Path) -> None:
    contract = "R1: Keep it."
    body = f"## Contract\n\n{contract}\n\n## Implementation Plan\n\nLater.\n"
    payload: JsonObject = {
        "phase": PHASE,
        "effort": EFFORT,
        "domain": "api-data",
        "requirements": ["R1"],
        "standing_constraints": ["missing-constraint"],
        "template_version": 1,
        "contract_sha256": compute_contract_sha256(contract),
    }
    record: Record = {
        "id": "bp-1",
        "record_type": "score:blueprint",
        "subject": PHASE,
        "payload": payload,
        "body": body,
        "lifecycle_state": "active",
        "relationships": {},
        "revision": "rev",
        "recorded_at": "2026-01-01T00:00:00Z",
    }

    class _Store:
        def records(self) -> list[Record]:
            return [record]

    with pytest.raises(
        RuntimeError, match="pinned standing constraint 'missing-constraint' is missing"
    ):
        build_review_brief(
            _Store(),  # pyright: ignore[reportArgumentType]  # The brief only reads records() before the missing pin fails.
            tmp_path,
            base="main",
            phase_head="HEAD",
            phase=PHASE,
            architecture_context=lambda _records, _paths: ("", frozenset[str]()),
        )


def test_missing_pinned_constraint_id_is_reported() -> None:
    with pytest.raises(RuntimeError, match="pinned standing constraint 'absent' is missing"):
        read_pinned_constraints([], ["absent"])


def test_repair_brief_scopes_the_lane_contract_and_prior_passes(
    blueprint_phase: tuple[Path, str, str],
) -> None:
    root, _base, _head = blueprint_phase
    failures = root / "failures.json"
    failures.write_text(
        json.dumps({"findings": [{"claim": JSON_FINDING}], "checks": [JSON_CHECK]}),
        encoding="utf-8",
    )
    result = _repair(
        root,
        "--lane",
        "gateway-lane",
        "--touches",
        "payments/gateway.py",
        "--requirements",
        "R1",
        "--failures-file",
        str(failures),
    )
    assert result.code == 0, result.err
    brief = result.out
    assert "# Repair brief: stripe (gateway-lane)" in brief
    assert "without weakening or altering the Locked Contract" in brief
    territory = brief.split("## Lane Territory", 1)[1].split("## ", 1)[0]
    assert "- `payments/gateway.py`" in territory
    assert "Edit only within this territory." in territory
    instructions = brief.split("## Lane Territory", 1)[0]
    assert "name the rule that the code breaks" in instructions
    assert "Fix every instance in this lane" in instructions
    assert "Report each instance outside this lane" in instructions
    assert JSON_FINDING in brief
    assert JSON_CHECK in brief
    assert CHECK_FAIL not in brief
    assert FINDING_CLAIM not in brief
    assert "LOCKED-R1-SENTINEL" in brief
    assert "Nested R1 detail" in brief
    assert "LOCKED-R2-UNRELATED" not in brief
    assert (
        f"**domain**: api-data; **contract_sha256**: `{_contract_sha256(root, [ARTIFACT])}`"
        in brief
    )
    assert ARTIFACT_TEXT.strip() in brief
    assert f"### `{ARTIFACT}`" in brief
    assert "## Architecture Context" in brief
    assert ARCH_COMPONENT in brief
    assert UNRELATED_COMPONENT not in brief
    assert STANDING_RULE in brief
    assert brief.index("### Round 1 (partial)") < brief.index("### Round 2 (repaired)")
    assert REPAIR_ONE in brief
    assert REPAIR_TWO in brief
    assert "base-round-1" in brief
    assert "result-round-2" in brief
    assert "fp-round-1" in brief
    assert "commit-round-2" in brief
    assert IMPL_PLAN not in brief
    assert EXEC_REPORT not in brief
    assert ASSESSMENT not in brief


def test_repair_brief_reads_store_failures_when_no_file_is_given(
    blueprint_phase: tuple[Path, str, str],
) -> None:
    root, _base, _head = blueprint_phase
    result = _repair(root, "--touches", "payments/gateway.py", "--requirements", "R1")
    assert result.code == 0, result.err
    brief = result.out
    assert FINDING_CLAIM in brief
    assert FINDING_BASIS in brief
    assert "human" in brief
    assert "`stripe:unit`" in brief
    assert "rev-fail-1" in brief
    assert "`fail`" in brief
    assert CHECK_FAIL in brief
    assert PASS_CHECK not in brief
    assert OTHER_FINDING not in brief
    assert UNRELATED_CHECK not in brief
    assert "LOCKED-R2-UNRELATED" not in brief
    assert "_Full phase branch (single lane)._" not in brief


def test_repair_brief_keeps_text_failures_verbatim(
    blueprint_phase: tuple[Path, str, str],
) -> None:
    root, _base, _head = blueprint_phase
    failures = root / "failures.txt"
    failures.write_text(TEXT_FAILURE + "\n", encoding="utf-8")
    result = _repair(root, "--failures-file", str(failures))
    assert result.code == 0, result.err
    assert TEXT_FAILURE in result.out
    assert "_Full phase branch (single lane)._" in result.out
    assert "# Repair brief: stripe\n" in result.out
    assert "(gateway-lane)" not in result.out


def test_repair_brief_fails_when_the_phase_is_missing(tmp_path: Path) -> None:
    _project(tmp_path)
    result = invoke("orchestra", ["repair-brief", "--phase", "nope"], tmp_path)
    assert result.code == 2
    assert "phase 'nope' not found" in result.err


def test_repair_brief_fails_when_a_pinned_artifact_is_missing(missing_artifact: Path) -> None:
    result = _repair(missing_artifact)
    assert result.code == 2
    assert f"missing pinned artifact: {MISSING_ARTIFACT}" in result.err


def test_repair_brief_reports_an_unreadable_failures_file(
    blueprint_phase: tuple[Path, str, str],
) -> None:
    root, _base, _head = blueprint_phase
    missing = root / "missing-failures.json"
    result = _repair(root, "--failures-file", str(missing))
    assert result.code == 2
    assert "cannot read failures file" in result.err
    assert str(missing) in result.err


def test_review_and_repair_briefs_fail_when_a_pinned_artifact_changes(
    blueprint_phase: tuple[Path, str, str],
) -> None:
    root, base, head = blueprint_phase
    (root / ARTIFACT).write_text(ARTIFACT_TEXT + "tampered\n", encoding="utf-8")
    review = _review(root, base, head)
    repair = _repair(root)
    assert review.code == 2
    assert "contract_sha256 mismatch" in review.err
    assert repair.code == 2
    assert "contract_sha256 mismatch" in repair.err


def test_review_and_repair_briefs_fail_when_the_contract_body_changes(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _blueprint(project, artifacts=[], constraints=[], protected=[])
    blueprint = project.resolve("score:blueprint", PHASE)
    body = str(blueprint.get("body") or "")
    project.update(blueprint["id"], body=body.replace("LOCKED-R1-SENTINEL", "LOCKED-R1-TAMPERED"))
    review = _review(tmp_path, "main", "HEAD")
    repair = _repair(tmp_path)
    assert review.code == 2
    assert "contract_sha256 mismatch" in review.err
    assert repair.code == 2
    assert "contract_sha256 mismatch" in repair.err


def test_blueprint_repeat_review_appends_prior_findings(
    blueprint_phase: tuple[Path, str, str],
) -> None:
    root, base, head = blueprint_phase
    project = open_store(root)
    create(
        project,
        "tuner:check-run",
        f"{PHASE}-review",
        {
            "criterion_id": f"{PHASE}-review",
            "phase": PHASE,
            "revision": base,
            "result": "fail",
            "effort": EFFORT,
            "method": "review",
            "signed_by": "",
            "evidence_kind": "review",
        },
        PRIOR_REVIEW_BODY,
    )
    brief = build_review_brief(
        project,
        root,
        base=base,
        phase_head=head,
        phase=PHASE,
        architecture_context=lambda _records, _paths: ("ARCH-CONTEXT-SENTINEL", frozenset[str]()),
    )
    assert PRIOR_FINDING in brief
    assert f"Reviewed revision: `{base}`" in brief
    assert "## Prior review" in brief
    assert "## Repair diff" in brief
    assert "## Affected callers" in brief
    repair_diff = brief.split("## Repair diff", 1)[1].split("## Affected callers", 1)[0]
    assert DIFF_LINE in repair_diff
    assert "## Phase diff" not in brief
    assert f"git diff {base}..{head}" in brief.split("## Repair diff", 1)[1]
    for sentinel in (
        IMPL_PLAN,
        "## Implementation Plan",
        REPAIR_ONE,
        REPAIR_TWO,
        EXEC_REPORT,
        ASSESSMENT,
        "## Prior Repair Passes",
    ):
        assert sentinel not in brief


@pytest.mark.parametrize(
    ("configured", "table", "error"),
    [
        pytest.param(
            True,
            (Path(__file__).resolve().parents[1] / "guards" / "owned_rules.toml").read_text(
                encoding="utf-8"
            ),
            None,
            id="real-rule-table",
        ),
        (True, None, "cannot load owned rules"),
        (True, "[[rule]\n", "cannot load owned rules"),
        (True, '[[rule]]\nname = "first"\nowner = "first.py"\n', "needs a one-line description"),
        (False, None, None),
    ],
)
def test_blueprint_review_reads_owned_rules_from_the_phase_worktree(
    blueprint_phase: tuple[Path, str, str],
    configured: bool,
    table: str | None,
    error: str | None,
) -> None:
    root, base, head = blueprint_phase
    if configured:
        config = root / "orchestra.toml"
        config.write_text(
            config.read_text(encoding="utf-8") + '\n[review]\nowned_rules = "rules/owners.toml"\n',
            encoding="utf-8",
        )
    if table is not None:
        _write(root, "rules/owners.toml", table)

    def render() -> str:
        return build_review_brief(
            open_store(root),
            root,
            base=base,
            phase_head=head,
            phase=PHASE,
            architecture_context=lambda _records, _paths: ("", frozenset[str]()),
        )

    if error is not None:
        with pytest.raises(RuntimeError, match=error):
            render()
        return
    brief = render()
    if not configured:
        assert "## Owned rules" not in brief
        return
    section = brief.split("## Owned rules\n\n", 1)[1].split("\n\n## ", 1)[0]
    assert table is not None
    data = load_toml(table)
    assert is_string_mapping(data)
    rules = data["rule"]
    assert isinstance(rules, list)
    expected: list[str] = []
    for rule in rules:
        assert is_string_mapping(rule)
        expected.append(f"- `{rule['name']}` (`{rule['owner']}`) — {rule['description']}")
    assert section.splitlines() == expected


def _owned_rules_lines(brief: str) -> list[str]:
    section = brief.split("## Owned rules\n\n", 1)[1]
    if "\n\n## " in section:
        section = section.split("\n\n## ", 1)[0]
    return section.strip().splitlines()


def test_repository_briefs_list_owned_rules_from_the_real_config(
    blueprint_phase: tuple[Path, str, str],
) -> None:
    root, base, head = blueprint_phase
    repo = Path(__file__).resolve().parents[2]
    owned_rules = load_project_config(repo).review.owned_rules
    assert owned_rules == "tests/guards/owned_rules.toml"
    table = (repo / owned_rules).read_text(encoding="utf-8")
    _write(root, owned_rules, table)
    config = root / "orchestra.toml"
    config.write_text(
        config.read_text(encoding="utf-8") + f'\n[review]\nowned_rules = "{owned_rules}"\n',
        encoding="utf-8",
    )
    data = load_toml(table)
    assert is_string_mapping(data)
    rules = data["rule"]
    assert isinstance(rules, list)
    expected: list[str] = []
    for rule in rules:
        assert is_string_mapping(rule)
        expected.append(f"- `{rule['name']}` (`{rule['owner']}`) — {rule['description']}")

    def render(phase: str | None) -> str:
        return build_review_brief(
            open_store(root),
            root,
            base=base,
            phase_head=head,
            phase=phase,
            architecture_context=lambda _records, _paths: ("", frozenset[str]()),
        )

    assert _owned_rules_lines(render(PHASE)) == expected
    assert _owned_rules_lines(render(None)) == expected


def test_repository_rules_reach_first_and_repeat_blueprint_reviews(
    blueprint_phase: tuple[Path, str, str],
) -> None:
    root, base, head = blueprint_phase
    config = root / "orchestra.toml"
    with config.open("a", encoding="utf-8") as stream:
        stream.write('\n[review]\nrules = "rules/repository.toml"\n')
    _write(
        root,
        "rules/repository.toml",
        '[[rule]]\nname = "preserve records"\ndescription = "Keep saved records."\n',
    )
    project = open_store(root)

    def render() -> str:
        return build_review_brief(
            project,
            root,
            base=base,
            phase_head=head,
            phase=PHASE,
            architecture_context=lambda _records, _paths: ("", frozenset[str]()),
        )

    first = render()
    create(
        project,
        "tuner:check-run",
        f"{PHASE}-review",
        {
            "criterion_id": f"{PHASE}-review",
            "phase": PHASE,
            "revision": base,
            "result": "fail",
            "effort": EFFORT,
            "method": "review",
            "signed_by": "",
            "evidence_kind": "review",
        },
        PRIOR_REVIEW_BODY,
    )
    repeat = render()
    assert "## Prior review" in repeat
    for brief in (first, repeat):
        assert "## Repository rules\n\n- `preserve records` — Keep saved records." in brief


def test_requested_comments_reach_a_blueprint_review(
    blueprint_phase: tuple[Path, str, str],
) -> None:
    root, base, head = blueprint_phase
    comment: JsonObject = {"id": "9", "body": "REQUESTED-COMMENT-SENTINEL"}

    brief = build_review_brief(
        open_store(root),
        root,
        base=base,
        phase_head=head,
        phase=PHASE,
        architecture_context=lambda _records, _paths: ("", frozenset[str]()),
        requested=(comment,),
    )

    assert "## Requested changes" in brief
    assert "## Owned rules" not in brief
    assert "REQUESTED-COMMENT-SENTINEL" in brief
    assert "blocking finding for each requested change" in brief
    assert brief.index("## Phase diff") < brief.index("## Requested changes")


def test_requested_comments_reach_a_review_without_a_blueprint(
    blueprint_phase: tuple[Path, str, str],
) -> None:
    root, base, head = blueprint_phase
    comment: JsonObject = {"id": "9", "body": "REQUESTED-COMMENT-SENTINEL"}

    brief = build_review_brief(
        open_store(root),
        root,
        base=base,
        phase_head=head,
        phase=None,
        architecture_context=lambda _records, _paths: ("", frozenset[str]()),
        requested=(comment,),
    )

    assert "## Requested changes" in brief
    assert "REQUESTED-COMMENT-SENTINEL" in brief
    assert "```json" in brief
    assert "blocking finding for each requested change" in brief


def test_a_prior_review_is_repeated_only_when_it_follows_the_diff_start(
    blueprint_phase: tuple[Path, str, str],
) -> None:
    root, base, head = blueprint_phase
    project = open_store(root)
    create(
        project,
        "tuner:check-run",
        f"{PHASE}-review",
        {
            "criterion_id": f"{PHASE}-review",
            "phase": PHASE,
            "revision": head,
            "result": "fail",
            "effort": EFFORT,
            "method": "review",
            "signed_by": "",
            "evidence_kind": "review",
        },
        PRIOR_REVIEW_BODY,
    )

    def context(_records: object, _paths: object) -> tuple[str, frozenset[str]]:
        return "", frozenset()

    _write(root, "later.txt", "later\n")
    later = _commit(root, "later.txt", message="Later")
    followed = build_review_brief(
        project,
        root,
        base=base,
        phase_head=later,
        phase=PHASE,
        architecture_context=context,
        since=base,
    )
    skipped = build_review_brief(
        project,
        root,
        base=base,
        phase_head=later,
        phase=PHASE,
        architecture_context=context,
        since=later,
    )

    assert PRIOR_FINDING in followed
    assert PRIOR_FINDING not in skipped
    with pytest.raises(RuntimeError, match="does not resolve"):
        scoped_prior_review(project, root, PHASE, "not-a-commit")


def test_repair_brief_fails_on_an_unknown_requirement_id(
    blueprint_phase: tuple[Path, str, str],
) -> None:
    root, _base, _head = blueprint_phase
    result = _repair(root, "--requirements", "R99")
    assert result.code == 2
    assert "unknown requirement id" in result.err


def test_repair_brief_dedupes_pinned_constraints_by_record_id(
    blueprint_phase: tuple[Path, str, str],
) -> None:
    root, _base, _head = blueprint_phase
    project = open_store(root)
    constraint_id = next(
        record["id"]
        for record in project.records()
        if record["record_type"] == "score:standing-constraint"
    )

    def context_by_id(
        _records: Sequence[Record], _touches: Sequence[str]
    ) -> tuple[str, frozenset[str]]:
        return DIFFERENT_FORMAT, frozenset({constraint_id})

    def context_by_substring(
        _records: Sequence[Record], _touches: Sequence[str]
    ) -> tuple[str, frozenset[str]]:
        return "**adapter-boundary** (area: payments)", frozenset[str]()

    skipped = build_repair_brief(
        project,
        root,
        phase=PHASE,
        touches=["payments/gateway.py"],
        architecture_context=context_by_id,
    )
    assert DIFFERENT_FORMAT in skipped
    assert STANDING_RULE not in skipped
    assert STANDING_BASIS not in skipped

    kept = build_repair_brief(
        project,
        root,
        phase=PHASE,
        touches=["payments/gateway.py"],
        architecture_context=context_by_substring,
    )
    assert "**adapter-boundary** (area: payments)" in kept
    assert STANDING_RULE in kept
    assert STANDING_BASIS in kept


def _failed_review(record_id: str, subject: str, criterion: str, revision: str) -> Record:
    return {
        "id": record_id,
        "record_type": "tuner:check-run",
        "subject": subject,
        "payload": {
            "phase": "ph",
            "criterion_id": criterion,
            "revision": revision,
            "result": "fail",
            "method": "review",
            "effort": "e",
            "signed_by": "",
        },
        "body": "",
        "lifecycle_state": "recorded",
        "relationships": {},
        "revision": "sha256:0",
        "recorded_at": "2026-11-07T00:00:00+00:00",
    }


def test_store_failures_list_each_failed_review_the_owner_selects() -> None:
    records = [
        _failed_review("rec-a", "ph-review", "ph-review", "rev-subject"),
        _failed_review("rec-b", "other-review", "ph-review", "rev-criterion"),
        _failed_review("rec-c", "ph:ad-hoc", "other-review", "rev-unnamed"),
    ]
    section = repair_brief._store_failures(records, "ph")
    assert "rev-subject" in section
    assert "rev-criterion" in section
    assert "rev-unnamed" not in section


PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR42mNgYGAAAAAEAAHI6uv5AAAAAElFTkSuQmCC"
)
PINNED_TEXT = "PINNED-NATIVE-SENTINEL\n"


def _native_phase(tmp_path: Path) -> tuple[Path, str, str, str, str]:
    project = _project(tmp_path)
    _approve(project)
    text_pin = publish(project, "note", tmp_path / "note.md", PINNED_TEXT.encode())["id"]
    image_pin = publish(project, "preview", tmp_path / "preview.png", PNG)["id"]
    digest = compute_blueprint_contract_sha256(
        tmp_path,
        CONTRACT.strip(),
        artifact_pins=[text_pin, image_pin],
        project=project,
    )
    create(
        project,
        "score:blueprint",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "domain": "api-data",
            "requirements": ["R1", "R2"],
            "artifact_pins": [text_pin, image_pin],
            "template_version": 1,
            "contract_sha256": digest,
        },
        f"## Contract\n\n{CONTRACT.strip()}\n\n## Implementation Plan\n\n{IMPL_PLAN}\n",
    )
    (tmp_path / ".git" / "info" / "exclude").write_text(".canon/\n")
    git = Git(tmp_path)
    git.text("branch", "-M", "main")
    _write(tmp_path, "orchestra.toml", TRUST_SURFACE_POLICY)
    base = _commit(tmp_path, "orchestra.toml", message="Pin the trust surface policy")
    git.text("switch", "-c", "phase")
    _write(tmp_path, "payments/gateway.py", f"{DIFF_LINE}\n")
    head = _commit(tmp_path, "payments/gateway.py", message="Change the gateway")
    return tmp_path, base, head, text_pin, image_pin


def test_review_and_repair_briefs_keep_native_pins_after_a_newer_publication(
    tmp_path: Path,
) -> None:
    root, base, head, text_pin, image_pin = _native_phase(tmp_path)
    project = open_store(root)
    (root / "note.md").write_text("CHECKOUT-DECOY\n", encoding="utf-8")
    publish(project, "note", root / "note.md", b"NEWER-NATIVE-SENTINEL\n", supersedes=text_pin)

    review = _review(root, base, head)
    repair = _repair(root)
    assert review.code == 0, review.err
    assert repair.code == 0, repair.err
    for brief in (review.out, repair.out):
        assert PINNED_TEXT.strip() in brief
        assert "NEWER-NATIVE-SENTINEL" not in brief
        assert "CHECKOUT-DECOY" not in brief
        assert f"### `{text_pin}`" in brief
        assert f"### `{image_pin}`" in brief
        assert f"orchestra artifact export --id {image_pin}" in brief
        assert "Binary artifact" in brief


def test_review_and_repair_briefs_stop_when_a_native_pin_is_unreadable(tmp_path: Path) -> None:
    root, base, head, text_pin, _image_pin = _native_phase(tmp_path)
    project = open_store(root)
    with closing(sqlite3.connect(project.store_path / "canon.db", isolation_level=None)) as db:
        db.execute("DELETE FROM content WHERE digest=?", (content_digest(PINNED_TEXT.encode()),))

    review = _review(root, base, head)
    repair = _repair(root)
    assert review.code != 0
    assert repair.code != 0
    assert text_pin in review.err
    assert text_pin in repair.err
