"""Tests for the 4-term `orchestra gate`, Ready/Draft `orchestra land`, and Phase 52 retirements."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort

from orchestra.canon.project import Project
from orchestra.canon.sections import body_sections
from orchestra.canon.types import JsonObject
from orchestra.canon.workspace import Workspace
from orchestra.conductor.landing import gate, land
from orchestra.conductor.landing.github_pr import GitHubPRError
from orchestra.conductor.landing.proof import CLEAN_SURFACE, render_proof_body
from orchestra.conductor.verification.phase_plan import load_phase_plan
from orchestra.conductor.verification.plan import VerificationPlan
from orchestra.conductor.verification.review.review_brief import build_review_brief
from orchestra.conductor.verification.standing_constraints import criterion_id
from orchestra.config.project_config import (
    TRIGGERS,
    ProjectConfigError,
    load_project_config,
)
from orchestra.score.planning.blueprint import compute_contract_sha256
from orchestra.score.planning.phase import read_phase
from orchestra.tools.github import GitHubCheck
from orchestra.tuner.catalog.select import (
    FIRED_TRIGGERS,
    GATING_TRIGGERS,
    select_checks,
)
from tests.interfaces.interfaces_support import invoke

EFFORT = "alpha"
PHASE = "p52-gate"
SURFACE = "Surface (Human Eyes)"
CLEAN_REVIEW = "verdict: PASS\nfindings: []\nintegration:\n  interfaces: i\n"
REPO_ROOT = Path(__file__).resolve().parents[2]

POLICY = """\
[verify.unit]
runner = ["true", "{tests}", "{report}"]

[land]
adapter = "github-pr"
merge = "human"

[checks.tests]
kind = "dynamic"
command = "true"
gate = "block"

[checks.lint]
kind = "static"
command = "true"
gate = "advise"

[checks.review]
kind = "review"
plugin = "review"
gate = "block"

[levels.phase]
trigger = "phase-verify"
budget = 60
checks = ["tests", "lint", "review"]
"""

POLICY_NO_PHASE_VERIFY = """\
[verify.unit]
runner = ["true", "{tests}", "{report}"]

[land]
adapter = "github-pr"
merge = "human"

[checks.tests]
kind = "dynamic"
command = "true"
gate = "block"

[checks.lint]
kind = "static"
command = "true"
gate = "advise"

[checks.review]
kind = "review"
plugin = "review"
gate = "block"

[levels.land]
trigger = "land"
budget = 60
checks = ["tests", "lint", "review"]
"""


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def _commit(cwd: Path, relative: str, text: str, message: str) -> str:
    target = cwd / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    _git(cwd, "add", relative)
    _git(cwd, "commit", "-qm", message)
    return _git(cwd, "rev-parse", "HEAD")


class _RecordingGitHub:
    def __init__(self, head: str) -> None:
        self.head = head
        self.created: list[tuple[str, str, str, str, bool]] = []
        self.checks_called = 0

    def push_branch(self, remote: str, branch: str) -> None:
        del remote, branch

    def find_pull_request(self, head: str) -> tuple[int, str] | None:
        del head
        return None

    def create_pull_request(
        self, head: str, base: str, title: str, body: str, *, draft: bool = False
    ) -> tuple[int, str]:
        self.created.append((head, base, title, body, draft))
        return 77, "https://github.com/o/r/pull/77"

    def update_pull_request(self, number: int, title: str, body: str) -> None:
        del number, title, body

    def pull_request_is_draft(self, number: int) -> bool:
        del number
        return False

    def set_pull_request_draft(self, number: int, *, draft: bool) -> None:
        del number, draft

    def head_sha(self, number: int) -> str:
        del number
        return self.head

    def checks(self, number: int) -> tuple[GitHubCheck, ...]:
        del number
        self.checks_called += 1
        return (GitHubCheck("CI", "completed", "success"),)


def _seed_blueprint_phase(
    tmp_path: Path,
    *,
    protected_paths: list[str] | None = None,
    work_item_done: bool = True,
    tests_pass: bool = True,
    review_pass: bool = True,
    policy: str = POLICY,
    blueprint: bool = True,
) -> tuple[Project, Path, Path, str]:
    root = tmp_path / "repo"
    root.mkdir()
    project = make_project(root)
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _commit(root, "orchestra.toml", policy, "policy")
    _commit(root, ".claude/gate-protected-paths.txt", "config/gate.toml\n", "protected list")
    _commit(root, "config/gate.toml", "v = 1\n", "gate file")
    _commit(root, "src/app.py", "X = 1\n", "app")
    _git(root, "branch", "-M", "main")

    seed_effort(project, EFFORT, PHASE)
    phase = project.resolve("score:phase", PHASE)
    worktree = root / ".worktrees" / PHASE
    project.update(
        phase["id"],
        body=(
            "## Problem\n\nShip the gate.\n\n## Approach\n\nKeep 4 terms.\n\n"
            "## Exit criteria\n\n- Gate passes\n\n"
            f"## Landing\n\n- Repo: `{root}`\n- Worktree: `{worktree}`\n"
            f"- Branch: `phase/{PHASE}`\n- Base: `main`\n"
        ),
    )
    if blueprint:
        contract = "R1: Gate enforces 4 terms.\n"
        create(
            project,
            "score:blueprint",
            f"{PHASE}-blueprint",
            {
                "phase": PHASE,
                "effort": EFFORT,
                "domain": "general",
                "requirements": ["R1"],
                "artifacts": [],
                "standing_constraints": [],
                "protected_paths": protected_paths or [],
                "template_version": 1,
                "contract_sha256": compute_contract_sha256(contract),
            },
            f"## Contract\n\n{contract}\n## Implementation Plan\n\nImplement 4-term gate.\n",
        )
    item = create(
        project,
        "score:work-item",
        f"{PHASE}-task",
        {
            "title": "Implement gate",
            "phase": PHASE,
            "kind": "deliver",
            "assignee": "agent",
            "effort": EFFORT,
            "requirements": ["R1"],
        },
        "## Description\n\nd",
    )
    if work_item_done:
        item = project.update(item["id"], transition="in_progress")
        project.update(item["id"], transition="done")

    _git(root, "branch", f"phase/{PHASE}", "main")
    (root / ".worktrees").mkdir(exist_ok=True)
    _git(root, "worktree", "add", "-q", str(worktree), f"phase/{PHASE}")
    head = _commit(worktree, "src/app.py", "X = 2\n", "phase change")

    if tests_pass:
        create(
            project,
            "tuner:check-run",
            f"{PHASE}-tests",
            {
                "phase": "p",
                "criterion_id": f"{PHASE}-tests",
                "check": "tests",
                "revision": head,
                "result": "pass",
                "effort": EFFORT,
                "method": "check",
                "signed_by": "",
                "runner": "orchestra",
            },
        )
    if review_pass:
        create(
            project,
            "tuner:check-run",
            f"{PHASE}-review",
            {
                "phase": "p",
                "criterion_id": f"{PHASE}-review",
                "check": "review",
                "revision": head,
                "result": "pass",
                "effort": EFFORT,
                "method": "review",
                "signed_by": "",
                "evidence_kind": "review",
            },
            CLEAN_REVIEW,
        )
    return project, root, worktree, head


def _record_head_passes(project: Project, revision: str) -> None:
    for check_id, method, extra in (
        ("tests", "check", {"runner": "orchestra"}),
        ("review", "review", {"evidence_kind": "review"}),
    ):
        payload: JsonObject = {
            "phase": "p",
            "criterion_id": f"{PHASE}-{check_id}",
            "check": check_id,
            "revision": revision,
            "result": "pass",
            "effort": EFFORT,
            "method": method,
            "signed_by": "",
        }
        payload.update(extra)
        create(project, "tuner:check-run", f"{PHASE}-{check_id}", payload)


def _declare_phase_paths(project: Project, *paths: str) -> None:
    phase = project.resolve("score:phase", PHASE)
    body = str(phase.get("body", ""))
    if "## Requirements" not in body:
        body = f"## Requirements\n\nR1: Gate enforces 4 terms.\n\n{body}"
    listing = "\n".join(paths)
    project.update(
        phase["id"],
        payload={"weight": "light"},
        body=f"{body.rstrip()}\n\n## Protected paths\n\n{listing}\n",
    )


def _approve_design(project: Project) -> None:
    del project


def test_three_term_gate_holds_without_acceptance_verify_task_or_continuity_question(
    tmp_path: Path,
) -> None:
    project, _root, worktree, _head = _seed_blueprint_phase(tmp_path)

    terms = gate.gate_terms(project, PHASE, head_worktree=worktree)
    assert [t.name for t in terms] == [
        "work-items-done",
        "check-at-head:tests",
        "reviewer-pass-at-head",
    ]
    assert gate.missing_terms(terms) == []


def test_trust_surface_edits_do_not_block_gate_and_surface_in_brief_and_proof(
    tmp_path: Path,
) -> None:
    policy = (
        POLICY + '\n[verification.trust_surface]\npaths = ["orchestra.toml", "config/*.toml"]\n'
    )
    project, _root, worktree, _head = _seed_blueprint_phase(tmp_path, policy=policy)
    head = _commit(worktree, "config/gate.toml", "v = 2\n", "edit trust surface config")
    _record_head_passes(project, head)

    terms = gate.gate_terms(project, PHASE, head_worktree=worktree)
    assert gate.missing_terms(terms) == []

    brief = build_review_brief(
        project,
        worktree,
        base="main",
        phase_head="HEAD",
        phase=PHASE,
        architecture_context=lambda _r, _p: ("", frozenset()),
    )
    assert "## Trust-surface edits" in brief
    assert "- config/gate.toml" in brief

    phase = project.resolve("score:phase", PHASE)

    body = render_proof_body(
        project.records(),
        worktree,
        read_phase(phase),
        store=project.project_root,
        head=head,
        base="main",
        missing=(),
        deviations=(),
    )
    assert "- **Trust surface modified:** config/gate.toml" in body_sections(body)[SURFACE]


def test_reviewer_pass_holds_after_clean_merge_of_base(tmp_path: Path) -> None:
    project, root, worktree, reviewed = _seed_blueprint_phase(tmp_path)
    _commit(root, "docs/note.md", "from main\n", "advance main")
    _git(worktree, "merge", "--no-edit", "main")
    assert _git(worktree, "rev-parse", "HEAD") != reviewed

    terms = gate.gate_terms(project, PHASE, head_worktree=worktree)
    reviewer = next(term for term in terms if term.name == "reviewer-pass-at-head")
    assert reviewer.holds, reviewer.detail
    assert gate.missing_terms(terms) == []


def test_gate_without_phase_verify_level_fails_closed_within_three_terms(tmp_path: Path) -> None:
    project, _root, worktree, _head = _seed_blueprint_phase(tmp_path, policy=POLICY_NO_PHASE_VERIFY)
    terms = gate.gate_terms(project, PHASE, head_worktree=worktree)
    assert [term.name for term in terms] == [
        "work-items-done",
        "check-at-head:catalog",
        "reviewer-pass-at-head",
    ]
    assert [term.name for term in gate.missing_terms(terms)] == ["check-at-head:catalog"]
    assert "check-catalog" not in {term.name for term in terms}


def test_land_draft_publishes_when_gate_fails_with_blockers_deviations_and_stabilize_log(
    tmp_path: Path,
) -> None:
    project, root, worktree, head = _seed_blueprint_phase(
        tmp_path, work_item_done=False, tests_pass=False, review_pass=False
    )
    pass_payload: JsonObject = {
        "phase": PHASE,
        "effort": EFFORT,
        "round": 1,
        "base_revision": head,
        "result_revision": head,
        "failure_fingerprints": ["pytest::test_gate"],
        "addressed": [],
        "lanes": ["lane-1"],
        "commits": [],
        "outcome": "contract-contradiction",
    }
    create(
        project,
        "conductor:repair-pass",
        f"{PHASE}-r1",
        pass_payload,
        "## Summary\n\nRequirement R1 conflicts with existing API\n",
    )

    client = _RecordingGitHub(head)
    result = land.land_phase(
        Workspace(root),
        PHASE,
        worktree,
        client,
        base="main",
        remote="origin",
        poll_interval_s=1,
        timeout_s=10,
        draft=True,
        blocker_summary="Circuit breaker tripped after round 1.",
        contract_deviations=("Kept legacy API signature intact.",),
    )

    assert result.draft is True
    assert result.result == "blocked"
    assert result.exit_code == 0
    assert client.checks_called == 0
    assert len(client.created) == 1
    _head_branch, _base, _title, body, is_draft = client.created[0]
    assert is_draft is True
    assert "## Contract Deviations" in body
    assert "Kept legacy API signature intact." in body
    assert "Round 1 contract contradiction" in body
    assert "## Blockers & Options" in body
    assert "Circuit breaker tripped after round 1." in body
    assert "missing work-items-done" in body
    assert "## Stabilize Log" in body
    assert "Round 1 (contract-contradiction)" in body

    landings = project.list("conductor:landing")
    assert len(landings) == 1
    assert landings[0]["payload"]["result"] == "blocked"


def test_land_ready_pr_includes_stabilize_log_and_contract_deviations(tmp_path: Path) -> None:
    project, root, worktree, head = _seed_blueprint_phase(tmp_path)
    create(
        project,
        "conductor:proof-packet",
        PHASE,
        {"phase": PHASE, "effort": EFFORT, "revision": head, "base": "main", "kind": "claims"},
        "## Summary\n\nAll green.\n\n## Verified (Block)\n\n- tests: pass\n\n## Surface (Human Eyes)\n\nNone.\n\n## Advisory\nnone\n\n## Diff\n\n1 file.\n",
    )
    create(
        project,
        "conductor:repair-pass",
        f"{PHASE}-r1",
        {
            "phase": PHASE,
            "effort": EFFORT,
            "round": 1,
            "base_revision": head,
            "result_revision": head,
            "failure_fingerprints": ["lint::sim108"],
            "addressed": ["lint::sim108"],
            "lanes": ["lane-1"],
            "commits": [head],
            "outcome": "repaired",
        },
        "## Summary\n\nFixed lint error\n",
    )
    client = _RecordingGitHub(head)
    result = land.land_phase(
        Workspace(root),
        PHASE,
        worktree,
        client,
        base="main",
        remote="origin",
        poll_interval_s=1,
        timeout_s=10,
        contract_deviations=("Deferred optional cache warming.",),
    )
    assert result.succeeded
    assert result.draft is False
    assert result.exit_code == 0
    assert client.checks_called == 1
    _branch, _base, _title, body, is_draft = client.created[0]
    assert is_draft is False
    assert "## Contract Deviations" in body
    assert "Deferred optional cache warming." in body
    assert "## Proof packet" in body
    assert "## Stabilize Log" in body
    assert "Round 1 (repaired)" in body


def test_ready_land_refreshes_a_packet_that_omits_external_comments(tmp_path: Path) -> None:
    project, root, worktree, head = _seed_blueprint_phase(tmp_path)
    url = "https://github.com/o/r/pull/7#discussion_r9"
    create(
        project,
        "tuner:finding",
        "comment:9:hash",
        {
            "claim": "comment 9",
            "needs": "none",
            "basis": url,
            "invalidated_when": "the comment body changes",
            "phase": PHASE,
            "effort": EFFORT,
        },
    )
    create(
        project,
        "conductor:proof-packet",
        PHASE,
        {"phase": PHASE, "effort": EFFORT, "revision": head, "base": "main", "kind": "claims"},
        "## Summary\n\nAll green.\n\n## Verified (Block)\n\n- tests: pass\n\n"
        "## Surface (Human Eyes)\n\nNone.\n\n## Advisory\nnone\n\n## Diff\n\n1 file.\n",
    )
    client = _RecordingGitHub(head)

    result = land.land_phase(
        Workspace(root),
        PHASE,
        worktree,
        client,
        base="main",
        remote="origin",
        poll_interval_s=1,
        timeout_s=10,
    )

    assert result.succeeded
    _branch, _base, _title, body, is_draft = client.created[0]
    assert is_draft is False
    assert url in body
    assert "## External comments" in body


def test_blocker_summary_without_draft_exits(tmp_path: Path) -> None:
    result = invoke(
        "orchestra",
        ["land", "--phase", PHASE, "--blocker-summary", "oops"],
        tmp_path,
    )
    assert result.code != 0
    assert "--draft" in result.err


def test_blocker_file_without_draft_exits(tmp_path: Path) -> None:
    blocker = tmp_path / "blockers.md"
    blocker.write_text("stuck\n", encoding="utf-8")
    result = invoke(
        "orchestra",
        ["land", "--phase", PHASE, "--blocker-file", str(blocker)],
        tmp_path,
    )
    assert result.code != 0
    assert "--draft" in result.err


def test_land_phase_rejects_blocker_summary_without_draft(tmp_path: Path) -> None:
    _project, root, worktree, head = _seed_blueprint_phase(tmp_path)
    with pytest.raises(ValueError, match="blocker_summary requires draft=True"):
        land.land_phase(
            Workspace(root),
            PHASE,
            worktree,
            _RecordingGitHub(head),
            base="main",
            remote="origin",
            poll_interval_s=1,
            timeout_s=10,
            draft=False,
            blocker_summary="oops",
        )


def test_draft_without_blockers_or_proof_packet_is_refused(tmp_path: Path) -> None:
    assert land.render_draft_blockers((), (), blocker_summary="") == ""
    _project, root, worktree, head = _seed_blueprint_phase(tmp_path)
    client = _RecordingGitHub(head)
    with pytest.raises(
        GitHubPRError, match="a draft pull request requires blocker details or a proof packet"
    ):
        land.land_phase(
            Workspace(root),
            PHASE,
            worktree,
            client,
            base="main",
            remote="origin",
            poll_interval_s=1,
            timeout_s=10,
            draft=True,
        )
    assert client.created == []


def test_retired_commands_triggers_and_modules_are_removed(tmp_path: Path) -> None:
    for retired in ("check", "close-batch"):
        res = invoke("orchestra", [retired, "--help"], tmp_path)
        assert res.code != 0

    for trigger in ("spec-approve", "design-approve", "plan-approve"):
        assert trigger not in TRIGGERS
        assert trigger not in FIRED_TRIGGERS
        assert trigger not in GATING_TRIGGERS
        (tmp_path / "orchestra.toml").write_text(
            '[verify.unit]\nrunner = ["true", "{tests}", "{report}"]\n'
            '[checks.c]\nkind = "static"\ncommand = "true"\n'
            f'[levels.lv]\ntrigger = "{trigger}"\nbudget = 60\nchecks = ["c"]\n',
            encoding="utf-8",
        )
        with pytest.raises(ProjectConfigError, match="unknown trigger"):
            load_project_config(tmp_path)

    for rel in (
        "orchestra/conductor/cli/check.py",
        "orchestra/conductor/tasks/close/close_batch.py",
        "orchestra/conductor/verification/levels/approve_gate.py",
        "orchestra/composer/architecture_change.py",
        "orchestra/views/architecture_proposal.py",
    ):
        assert not (REPO_ROOT / rel).exists(), rel


def test_a_draft_landing_leaves_no_packet_for_a_later_ready_landing(tmp_path: Path) -> None:
    project, root, worktree, head = _seed_blueprint_phase(tmp_path)

    def run(client: _RecordingGitHub, *, draft: bool) -> None:
        land.land_phase(
            Workspace(root),
            PHASE,
            worktree,
            client,
            base="main",
            remote="origin",
            poll_interval_s=1,
            timeout_s=10,
            draft=draft,
            blocker_summary="stuck" if draft else "",
        )

    drafted = _RecordingGitHub(head)
    run(drafted, draft=True)

    [(_, _, _, body, _)] = drafted.created
    assert "### Verified (Block)" in body
    assert project.list("conductor:proof-packet") == []

    run(_RecordingGitHub(head), draft=False)
    [packet] = project.list("conductor:proof-packet")
    assert packet["payload"]["revision"] == head
    assert "- **Gate:** `READY`" in str(packet.get("body"))

    redrafted = _RecordingGitHub(head)
    run(redrafted, draft=True)
    [(_, _, _, body, _)] = redrafted.created
    assert "- **Gate:** `BLOCKED` (draft)" in body
    assert "`READY`" not in body


def test_draft_proof_packet_lists_each_check_and_the_review_that_did_not_run(
    tmp_path: Path,
) -> None:
    _project, root, worktree, head = _seed_blueprint_phase(
        tmp_path, tests_pass=False, review_pass=False
    )
    client = _RecordingGitHub(head)
    land.land_phase(
        Workspace(root),
        PHASE,
        worktree,
        client,
        base="main",
        remote="origin",
        poll_interval_s=1,
        timeout_s=10,
        draft=True,
    )

    [(_, _, _, body, _)] = client.created
    verified = body.split("### Verified (Block)", 1)[1]
    verified = verified.split("### Advisory", 1)[0].split("</details>", 1)[0]
    assert [line.split(" — ")[0] for line in verified.strip().splitlines()] == [
        "- **Not verified:** `check-at-head:tests`",
        "- **Not verified:** `req:R1`",
        "- **Not verified:** `reviewer-pass-at-head`",
    ]
    assert "- **Gate:** `BLOCKED` (draft)" in body
    assert "<details><summary>Gate receipt...</summary>" in body
    assert "- `check:lint` not-run" in body.split("### Advisory")[1]
    assert "## What changed" in body


def _render(project: Project, worktree: Path, head: str) -> dict[str, str]:
    body = render_proof_body(
        project.records(),
        worktree,
        read_phase(project.resolve("score:phase", PHASE)),
        store=project.project_root,
        head=head,
        base="main",
        missing=(),
        deviations=(),
    )
    return body_sections(body)


def test_green_proof_packet_is_silent_in_surface_and_advisory(tmp_path: Path) -> None:
    project, _root, worktree, head = _seed_blueprint_phase(tmp_path)

    sections = _render(project, worktree, head)

    assert list(sections) == ["Summary", "Verified (Block)", SURFACE, "Advisory", "Diff"]
    assert "- **Gate:** `READY`" in sections["Summary"]
    assert "`tests`" in sections["Verified (Block)"]
    assert f"`review` PASS at {head[:12]}" in sections["Verified (Block)"]
    assert "`req:R1`" in sections["Verified (Block)"]
    assert "Not verified" not in sections["Verified (Block)"]
    assert sections[SURFACE] == CLEAN_SURFACE
    assert sections["Advisory"].startswith("- `check:lint` not-run")


def test_non_blocking_review_findings_split_into_surface_and_advisory(tmp_path: Path) -> None:
    project, _root, worktree, head = _seed_blueprint_phase(tmp_path)
    review = next(
        r
        for r in project.records()
        if r["record_type"] == "tuner:check-run" and r["payload"].get("method") == "review"
    )
    findings = "".join(
        f"  - task: phase\n    kind: spec-gap\n    expected: e\n    observed: {observed}\n"
        f"    severity: {severity}\n    blocking: false\n"
        for observed, severity in (("a trade-off", "judgment"), ("a nit", "minor"))
    )
    project.create(
        record_type="tuner:check-run",
        subject=review["subject"],
        payload=dict(review["payload"]),
        body=f"verdict: PASS\nfindings:\n{findings}integration:\n  interfaces: i\n",
    )

    sections = _render(project, worktree, head)

    assert "- **Reviewer judgment:** phase spec-gap: a trade-off" in sections[SURFACE]
    assert "a nit" not in sections[SURFACE]
    assert "- Reviewer minor: phase spec-gap: a nit" in sections["Advisory"]


def test_proof_packet_after_a_clean_base_merge_reads_the_reviewed_commit(tmp_path: Path) -> None:
    project, root, worktree, reviewed = _seed_blueprint_phase(tmp_path)
    _commit(root, "docs/note.md", "from main\n", "advance main")
    _git(worktree, "merge", "--no-edit", "main")

    sections = _render(project, worktree, _git(worktree, "rev-parse", "HEAD"))

    assert f"read at the reviewed commit `{reviewed[:12]}`" in sections["Summary"]
    assert "`tests`" in sections["Verified (Block)"]
    assert f"`review` PASS at {reviewed[:12]}" in sections["Verified (Block)"]


def test_proof_packet_names_a_retried_check_and_an_unreadable_review(tmp_path: Path) -> None:
    project, _root, worktree, head = _seed_blueprint_phase(tmp_path)
    for record in list(project.records()):
        if record["record_type"] != "tuner:check-run":
            continue
        payload = dict(record["payload"])
        if payload.get("method") != "review":
            payload["flaky"] = True
        project.create(record_type="tuner:check-run", subject=record["subject"], payload=payload)

    sections = _render(project, worktree, head)

    assert "- **Reviewer notes unavailable:**" in sections[SURFACE]
    assert "- `check:tests` passed only on a retry" in sections["Advisory"]


def _suite_mode(mode: str) -> str:
    return f"""
[verification]
full_suite = "{mode}"

[verify.test-impacted]
full_suite = ["tests"]

[merge_evidence]
adapter = "github-actions"

[ci]
checks = ["tests"]

[checks.test-impacted]
kind = "dynamic"
plugin = "test-impacted"
"""


@pytest.mark.parametrize(
    ("mode", "selected"),
    [("ci", "test-impacted"), ("local", "tests")],
)
def test_the_gate_and_the_proof_plan_select_the_checks_of_the_mode(
    tmp_path: Path, mode: str, selected: str
) -> None:
    project, _root, worktree, head = _seed_blueprint_phase(
        tmp_path, policy=POLICY + _suite_mode(mode)
    )
    config = load_project_config(worktree)

    driver = {item.check.id for item in select_checks(config, "phase-verify")}
    plan = load_phase_plan(
        project.records(),
        read_phase(project.resolve("score:phase", PHASE)),
        repo=worktree,
        base="main",
        head=head,
        config=config,
        quarantined=frozenset(),
    )
    terms = [term.name for term in gate.gate_terms(project, PHASE, head_worktree=worktree)]

    assert driver == {selected, "lint", "review"}
    assert isinstance(plan, VerificationPlan)
    assert {ob.verifiers[0] for ob in plan.obligations if ob.source == "catalog"} == driver
    assert f"check-at-head:{selected}" in terms
    assert len({"check-at-head:tests", "check-at-head:test-impacted"}.intersection(terms)) == 1


def test_a_constraint_bound_to_a_suite_that_ci_runs_names_the_mode(tmp_path: Path) -> None:
    project, _root, worktree, _head = _seed_blueprint_phase(
        tmp_path, policy=POLICY + _suite_mode("ci")
    )
    _bind_constraint(project, "tests")

    terms = {term.name: term for term in gate.gate_terms(project, PHASE, head_worktree=worktree)}

    detail = terms["plan-block-obligations-at-head"].detail
    assert 'verification.full_suite is "ci"' in detail
    assert "bind the constraint to a check that phase verification selects" in detail


def test_a_constraint_bound_to_a_suite_is_runnable_in_local_mode(tmp_path: Path) -> None:
    project, _root, worktree, _head = _seed_blueprint_phase(
        tmp_path, policy=POLICY + _suite_mode("local")
    )
    _bind_constraint(project, "tests")

    terms = [term.name for term in gate.gate_terms(project, PHASE, head_worktree=worktree)]

    assert "plan-block-obligations-at-head" not in terms


def _bind_constraint(project: Project, check: str) -> None:
    constraint = create(
        project,
        "score:standing-constraint",
        "no-eval",
        {"area": "core", "rule": "Forbid eval.", "check": check},
        "## Basis\n\nSafety.\n",
    )
    blueprint = project.resolve("score:blueprint", f"{PHASE}-blueprint")
    project.supersede(blueprint["id"], payload={"standing_constraints": [constraint["id"]]})


@pytest.mark.parametrize(
    ("check", "extra", "reason"),
    [
        pytest.param(
            "land-scan",
            '\n[checks.land-scan]\nkind = "static"\ncommand = "true"\n'
            '[levels.land-extra]\ntrigger = "land"\nbudget = 60\nchecks = ["land-scan"]\n',
            "standing constraint 'no-eval' is bound to check 'land-scan', "
            "which phase-verify does not select",
            id="land-only-check",
        ),
        pytest.param("", "", "standing constraint 'no-eval' has no check", id="blank-check"),
        pytest.param(
            "js-lint",
            '\n[checks.js-lint]\nkind = "static"\ncommand = "true"\nscope = ["**/*.js"]\n'
            '[levels.js]\ntrigger = "phase-verify"\nbudget = 60\nchecks = ["js-lint"]\n',
            "standing constraint 'no-eval' is bound to check 'js-lint', "
            "whose scope matches no changed path",
            id="scoped-out-check",
        ),
    ],
)
def test_a_constraint_that_can_never_pass_fails_the_plan_by_name(
    tmp_path: Path, check: str, extra: str, reason: str
) -> None:
    project, _root, worktree, head = _seed_blueprint_phase(tmp_path, policy=POLICY + extra)
    _bind_constraint(project, check)

    terms = {term.name: term for term in gate.gate_terms(project, PHASE, head_worktree=worktree)}

    assert terms["plan-block-obligations-at-head"].detail == reason
    with pytest.raises(ValueError, match="cannot derive the verification plan"):
        _render(project, worktree, head)
    draft = render_proof_body(
        project.records(),
        worktree,
        read_phase(project.resolve("score:phase", PHASE)),
        store=project.project_root,
        head=head,
        base="main",
        missing=(terms["plan-block-obligations-at-head"],),
        deviations=(),
        draft=True,
    )
    assert f"- **Verification plan unavailable:** {reason}" in body_sections(draft)[SURFACE]


def test_proof_packet_judges_evidence_against_the_landing_base(tmp_path: Path) -> None:
    project, root, worktree, reviewed = _seed_blueprint_phase(tmp_path)
    _git(root, "branch", "release", "main")
    _commit(root, "docs/note.md", "from main\n", "advance main")
    _git(worktree, "merge", "--no-edit", "main")

    body = render_proof_body(
        project.records(),
        worktree,
        read_phase(project.resolve("score:phase", PHASE)),
        store=project.project_root,
        head=_git(worktree, "rev-parse", "HEAD"),
        base="release",
        missing=(),
        deviations=(),
    )

    assert f"`review` PASS at {reviewed[:12]}" in body_sections(body)["Verified (Block)"]


def test_review_brief_summary_separates_proved_obligations_from_signals(tmp_path: Path) -> None:
    policy = (
        POLICY
        + '\n[checks.sign-off]\nkind = "human"\ncommand = "true"\ndisposition = "surface"\n'
        + '[levels.human]\ntrigger = "phase-verify"\nbudget = 60\nchecks = ["sign-off"]\n'
    )
    project, _root, worktree, head = _seed_blueprint_phase(tmp_path, policy=policy)
    _bind_constraint(project, "true")
    blueprint = project.resolve("score:blueprint", f"{PHASE}-blueprint")
    project.supersede(blueprint["id"], payload={"domain": "api-data"})
    constraint = project.resolve("score:standing-constraint", "no-eval")
    create(
        project,
        "tuner:check-run",
        f"{PHASE}-no-eval",
        {
            "phase": "p",
            "criterion_id": criterion_id(constraint["id"]),
            "revision": head,
            "result": "pass",
            "effort": EFFORT,
            "method": "check",
            "runner": "orchestra",
            "signed_by": "",
        },
        "CHECK-RUN-SENTINEL",
    )
    item = next(r for r in project.records() if r["record_type"] == "score:work-item")
    create(
        project,
        "conductor:execution-report",
        item["subject"],
        {
            "work_item": item["subject"],
            "result": "pass",
            "verdict": "pass",
            "revision": head,
            "effort": EFFORT,
        },
        "## Evidence\n\nREPORT-SENTINEL\n",
    )

    brief = build_review_brief(
        project,
        worktree,
        base="main",
        phase_head="HEAD",
        phase=PHASE,
        architecture_context=lambda _r, _p: ("", frozenset()),
    )

    summary = brief.split("## Verification Plan Summary", 1)[1].split("## Phase diff", 1)[0]
    proved = next(line for line in summary.splitlines() if line.startswith("Mechanically"))
    assert "`tests`" in proved
    assert "`inv:no-eval`" in proved
    assert "`review`" not in proved
    assert "lint" not in proved
    assert "req:" not in proved
    signals = summary.split("Audit closely:", 1)[1]
    assert "- `check:sign-off` not-run" in signals
    assert "- Unbacked: `domain:" in signals
    assert "CHECK-RUN-SENTINEL" not in brief
    assert "REPORT-SENTINEL" not in brief


def test_a_deletion_does_not_bring_a_scoped_check_into_the_phase_plan(tmp_path: Path) -> None:
    policy = (
        POLICY
        + '\n[checks.js-lint]\nkind = "static"\ncommand = "true"\nscope = ["**/*.js"]\n'
        + '[levels.js]\ntrigger = "phase-verify"\nbudget = 60\nchecks = ["js-lint"]\n'
    )
    project, root, worktree, _head = _seed_blueprint_phase(tmp_path, policy=policy)
    _commit(root, "web/old.js", "x\n", "add js on main")
    _git(worktree, "merge", "--no-edit", "main")
    _git(worktree, "rm", "-q", "web/old.js")
    _git(worktree, "commit", "-qm", "delete js")
    head = _git(worktree, "rev-parse", "HEAD")
    _record_head_passes(project, head)

    terms = gate.gate_terms(project, PHASE, head_worktree=worktree)

    assert "check-at-head:js-lint" not in {term.name for term in terms}
    _bind_constraint(project, "js-lint")
    terms = gate.gate_terms(project, PHASE, head_worktree=worktree)
    (plan_term,) = [t for t in terms if t.name == "plan-block-obligations-at-head"]
    assert "whose scope matches no changed path" in plan_term.detail


def test_a_deletion_still_brings_a_scoped_plugin_check_into_the_phase_plan(tmp_path: Path) -> None:
    policy = (
        POLICY
        + '\n[checks.js-review]\nkind = "review"\nplugin = "review"\nscope = ["**/*.js"]\n'
        + '[levels.js]\ntrigger = "phase-verify"\nbudget = 60\nchecks = ["js-review"]\n'
    )
    project, root, worktree, _head = _seed_blueprint_phase(tmp_path, policy=policy)
    _commit(root, "web/old.js", "x\n", "add js on main")
    _git(worktree, "merge", "--no-edit", "main")
    _git(worktree, "rm", "-q", "web/old.js")
    _git(worktree, "commit", "-qm", "delete js")
    _record_head_passes(project, _git(worktree, "rev-parse", "HEAD"))
    _bind_constraint(project, "js-review")

    plan = load_phase_plan(
        project.records(),
        read_phase(project.resolve("score:phase", PHASE)),
        repo=worktree,
        base="main",
        head=_git(worktree, "rev-parse", "HEAD"),
        config=load_project_config(worktree),
        quarantined=frozenset(),
    )

    assert isinstance(plan, VerificationPlan)
    assert "check:js-review" in {ob.id for ob in plan.blocking}
