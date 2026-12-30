"""`orchestra gate` and the gate step of `orchestra land` over a temp store and a temp git repo."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from canon_support import create, make_project
from conductor_support import (
    EFFORT,
    PHASE,
    Cli,
    Phase,
    _land_args,
    _landing,
    _packet,
    _review_repo_head,
    seed,
    write_policy,
)
from conftest import REPO_ROOT, git

from orchestra.canon.project import Project, open_store
from orchestra.cli import main as cli_main
from orchestra.conductor.landing import gate, landing
from orchestra.config.project_config import load_project_config
from orchestra.score.planning.phase import current_phase_model

OTHER_HEAD = "b" * 40


def _orchestra(
    store: Path, *args: str, cwd: Path | None = None
) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k not in {"ORCHESTRA_STORE", "CANON_STORE"}}
    env["PYTHONPATH"] = os.pathsep.join(
        dict.fromkeys([str(REPO_ROOT), *filter(None, [env.get("PYTHONPATH")])])
    )
    return subprocess.run(
        [sys.executable, "-m", "orchestra.cli", *args, "--store", str(store)],
        capture_output=True,
        text=True,
        cwd=str(cwd or store),
        env=env,
    )


@pytest.fixture
def phase(store: Path, cli: Cli) -> Phase:
    return seed(store, cli)


def _green_worktree(phase: Phase) -> str:
    worktree = phase.repo / ".worktrees" / PHASE
    git(phase.repo, "worktree", "add", "-q", str(worktree), "phase/x")
    head = git(worktree, "rev-parse", "HEAD").stdout.strip()
    phase.check_run(revision=head)
    phase.review(revision=head)
    return head


def test_gate_holds_when_every_term_is_met(phase: Phase) -> None:
    _green_worktree(phase)
    result = _orchestra(phase.store, "gate", PHASE)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "gate holds" in result.stdout
    assert phase.missing() == []
    assert [term.name for term in gate.gate_terms(open_store(phase.store), PHASE)] == [
        "work-items-done",
        "reviewer-pass-at-head",
    ]


def test_gate_holds_reports_json(phase: Phase) -> None:
    _green_worktree(phase)
    result = _orchestra(phase.store, "gate", PHASE, "--json")
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout) == {"phase": PHASE, "holds": True, "missing": []}


def test_gate_holds_with_required_suite_passing_at_head(phase: Phase) -> None:
    head = _green_worktree(phase)
    phase.set_suite_policy("required")
    phase.suite_run(revision=head)
    assert _orchestra(phase.store, "gate", PHASE).returncode == 0
    assert phase.term("check-at-head:suite").holds


def test_gate_holds_with_failing_advisory_suite(phase: Phase) -> None:
    _green_worktree(phase)
    phase.set_suite_policy("advisory")
    phase.suite_run("fail")
    assert _orchestra(phase.store, "gate", PHASE).returncode == 0


def test_gate_holds_at_the_landing_worktree_head(store: Path, cli: Cli) -> None:
    phase = seed(store, cli, review=False, runner_check=False)
    worktree = phase.repo / ".worktrees" / PHASE
    git(phase.repo, "worktree", "add", "-q", str(worktree), "phase/x")
    head = git(worktree, "rev-parse", "HEAD").stdout.strip()
    phase.check_run(revision=head)
    phase.review(revision=head)
    assert _orchestra(store, "gate", PHASE).returncode == 0


def test_gate_names_undone_work_item(store: Path, cli: Cli) -> None:
    seed(store, cli, verification="in_progress")
    result = _orchestra(store, "gate", PHASE, "--json")
    assert result.returncode == 1
    assert json.loads(result.stdout)["missing"] == [
        "work-items-done",
    ]


def test_gate_names_missing_review(store: Path, cli: Cli) -> None:
    seed(store, cli, review=False)
    result = _orchestra(store, "gate", PHASE)
    assert result.returncode == 1
    assert "reviewer-pass-at-head" in result.stdout
    assert "no review check-run" in result.stdout


def test_gate_names_missing_review_when_latest_review_fails(phase: Phase) -> None:
    phase.review("fail")
    assert phase.missing() == ["reviewer-pass-at-head"]
    assert "result is fail" in phase.term("reviewer-pass-at-head").detail


def test_gate_names_missing_suite(phase: Phase) -> None:
    phase.set_suite_policy("required")
    result = _orchestra(phase.store, "gate", PHASE, "--json")
    assert result.returncode == 1
    assert json.loads(result.stdout)["missing"] == [
        "check-at-head:suite",
    ]


def test_gate_names_missing_suite_at_a_stale_head(phase: Phase) -> None:
    phase.set_suite_policy("required")
    phase.suite_run(revision=OTHER_HEAD)
    assert phase.missing() == ["check-at-head:suite"]


@pytest.mark.parametrize(
    ("checked", "head", "expected"),
    [
        pytest.param(lambda h: f" {h[:7].upper()} ", lambda h: h, True, id="whitespace-and-case"),
        pytest.param(lambda h: h[:4], lambda h: h[:4], True, id="exact-short"),
        pytest.param(lambda h: h[:7], lambda h: h, True, id="seven-prefix"),
        pytest.param(lambda h: h, lambda h: h[:7], True, id="reverse-seven-prefix"),
        pytest.param(lambda h: h[:8], lambda h: h, True, id="longer-prefix"),
        pytest.param(lambda h: h, lambda h: h[:8], True, id="reverse-longer-prefix"),
        pytest.param(lambda h: h[:6], lambda h: h, False, id="six-prefix"),
        pytest.param(lambda h: "", lambda h: h, False, id="empty-checked"),
        pytest.param(lambda h: h[:7], lambda h: "", False, id="empty-head"),
        pytest.param(lambda h: "g" * 10, lambda h: h, False, id="unrelated"),
    ],
)
def test_gate_terms_revision_policy_matrix(
    phase: Phase,
    checked: Callable[[str], str],
    head: Callable[[str], str],
    expected: bool,
) -> None:
    phase.review(revision=head(phase.head))
    phase.check_run(revision=checked(phase.head))
    phase.set_suite_policy("required")
    phase.suite_run(revision=checked(phase.head))

    terms = {term.name: term for term in gate.gate_terms(open_store(phase.store), PHASE)}

    assert terms["check-at-head:suite"].holds is expected


def test_gate_fails_closed_when_the_reviewed_commit_does_not_resolve(phase: Phase) -> None:
    phase.review(revision=OTHER_HEAD)

    term = phase.term("plan-block-obligations-at-head")

    assert not term.holds
    assert "does not resolve" in term.detail


def test_gate_fails_closed_when_the_effort_is_missing(phase: Phase) -> None:
    project = open_store(phase.store)
    records = [r for r in project.records() if r["record_type"] != "score:effort"]
    model = current_phase_model(PHASE, records)
    assert model is not None

    terms = gate.gate_terms_for(
        records,
        model,
        landing.phase_place(model, phase.store),
        store=phase.store,
        config=load_project_config(phase.store),
    )

    (term,) = [t for t in terms if t.name == "plan-block-obligations-at-head"]
    assert not term.holds
    assert f"effort {EFFORT!r} not found" in term.detail


def test_gate_blocks_a_human_check_with_no_gate_or_disposition(phase: Phase) -> None:
    _green_worktree(phase)
    policy = phase.store / "orchestra.toml"
    policy.write_text(
        policy.read_text(encoding="utf-8")
        + '\n[checks.sign-off]\nkind = "human"\ncommand = "true"\n'
        + '[levels.human]\ntrigger = "phase-verify"\nbudget = 60\nchecks = ["sign-off"]\n',
        encoding="utf-8",
    )

    assert phase.missing() == ["check-at-head:sign-off"]


def test_gate_names_every_missing_term_at_once(store: Path, cli: Cli) -> None:
    phase = seed(store, cli, verification="planned", review=False, runner_check=False)
    phase.set_suite_policy("required")
    result = _orchestra(store, "gate", PHASE, "--json")
    assert result.returncode == 1
    assert json.loads(result.stdout)["missing"] == [
        "work-items-done",
        "check-at-head:suite",
        "reviewer-pass-at-head",
    ]


def test_gate_names_missing_unknown_phase(phase: Phase) -> None:
    result = _orchestra(phase.store, "gate", "no-such-phase")
    assert result.returncode == 2
    assert "not found" in result.stderr


def test_gate_needs_human_finding_blocks_an_otherwise_green_gate(phase: Phase) -> None:
    _green_worktree(phase)
    assert _orchestra(phase.store, "gate", PHASE).returncode == 0
    phase.finding()
    result = _orchestra(phase.store, "gate", PHASE)
    assert result.returncode == 1
    assert "reviewer-pass-at-head" in result.stdout
    assert "open human findings: review-gate-phase-spec-gap" in result.stdout


def test_gate_needs_human_finding_clears_when_needs_is_none(phase: Phase) -> None:
    _green_worktree(phase)
    finding = phase.finding()
    assert _orchestra(phase.store, "gate", PHASE).returncode == 1
    result = phase.cli(
        "update",
        "--type",
        "tuner:finding",
        "--id",
        finding["id"],
        "--payload",
        json.dumps({"needs": "none"}),
        "--expected-revision",
        finding["revision"],
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert _orchestra(phase.store, "gate", PHASE).returncode == 0


def test_gate_needs_human_finding_ignores_needs_none(phase: Phase) -> None:
    _green_worktree(phase)
    phase.finding(needs="none")
    assert _orchestra(phase.store, "gate", PHASE).returncode == 0


def test_gate_needs_human_finding_ignores_other_efforts(phase: Phase) -> None:
    _green_worktree(phase)
    phase.create("score:effort", "other-effort", {"goal": "g", "kind": "deliver"})
    phase.create(
        "tuner:finding",
        "elsewhere",
        {
            "claim": "c",
            "basis": "b",
            "invalidated_when": "i",
            "effort": "other-effort",
            "needs": "human",
        },
        "## Evidence\n\ne\n\n## Consequence\n\nc\n\n## Follow-up\n\nf",
    )
    assert _orchestra(phase.store, "gate", PHASE).returncode == 0


def _worktree_phase(store: Path, cli: Cli, *landing_lines: str) -> tuple[Phase, Path, str]:
    phase = seed(
        store,
        cli,
        review=False,
        runner_check=False,
        landing_lines=landing_lines,
    )
    worktree = phase.repo / ".worktrees" / PHASE
    git(phase.repo, "worktree", "add", "-q", str(worktree), "phase/x")
    head = git(worktree, "rev-parse", "HEAD").stdout.strip()
    phase.check_run(revision=head)
    phase.review(revision=head)
    return phase, worktree, head


def _commit(worktree: Path, relative: str) -> None:
    path = worktree / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("changed\n")
    git(worktree, "add", "-A", "--", ".")
    git(worktree, "commit", "-qm", f"touch {relative}")


def test_unversioned_store_commit_after_review_holds(store: Path, cli: Cli) -> None:
    phase, worktree, _ = _worktree_phase(store, cli)
    _commit(worktree, ".canon/log.jsonl")
    assert phase.missing() == []
    assert _orchestra(store, "gate", PHASE).returncode == 0


def test_code_commit_after_review_refuses(store: Path, cli: Cli) -> None:
    phase, worktree, _ = _worktree_phase(store, cli)
    _commit(worktree, "src/new.py")
    _commit(worktree, ".canon/config.json")
    assert phase.missing() == ["reviewer-pass-at-head"]
    assert "src/new.py" in phase.term("reviewer-pass-at-head").detail
    result = _orchestra(store, "gate", PHASE)
    assert result.returncode == 1
    assert "reviewer-pass-at-head" in result.stdout
    assert "src/new.py" in result.stdout


@pytest.mark.parametrize("relative", [".canon/schemas/conductor.json", ".canon/config.json"])
def test_versioned_store_commit_after_review_refuses(store: Path, cli: Cli, relative: str) -> None:
    phase, worktree, _ = _worktree_phase(store, cli)
    _commit(worktree, relative)
    assert phase.missing() == ["reviewer-pass-at-head"]
    assert relative in phase.term("reviewer-pass-at-head").detail


def test_head_that_does_not_descend_from_review_refuses(store: Path, cli: Cli) -> None:
    phase = seed(store, cli, review=False, runner_check=False)
    worktree = phase.repo / ".worktrees" / PHASE
    git(phase.repo, "worktree", "add", "-q", str(worktree), "phase/x")
    git(phase.repo, "checkout", "-q", "--detach", "main")
    git(phase.repo, "commit", "--allow-empty", "-qm", "side")
    side = git(phase.repo, "rev-parse", "HEAD").stdout.strip()
    git(phase.repo, "checkout", "-q", "main")
    phase.review(revision=side)
    assert "does not descend" in phase.term("reviewer-pass-at-head").detail
    assert not phase.term("reviewer-pass-at-head").holds


def test_gate_fails_when_descent_git_read_fails(store: Path, cli: Cli) -> None:
    unknown = "f" * 40
    phase = seed(store, cli, review=False, runner_check=False)
    worktree = phase.repo / ".worktrees" / PHASE
    git(phase.repo, "worktree", "add", "-q", str(worktree), "phase/x")
    phase.review(revision=unknown)
    with pytest.raises(gate.DescentReadError, match="merge-base"):
        phase.term("reviewer-pass-at-head")
    result = _orchestra(store, "gate", PHASE)
    assert result.returncode == 2
    assert "merge-base" in result.stderr
    assert unknown in result.stderr or "not a valid" in result.stderr.lower()
    assert "reviewer-pass-at-head" not in result.stdout


def test_no_worktree_reviewer_holds_without_a_descent_term(phase: Phase) -> None:
    terms = {t.name: t for t in gate.gate_terms(open_store(phase.store), PHASE)}
    assert "head-descends-from-review" not in terms
    assert terms["reviewer-pass-at-head"].holds


def test_gate_head_evidence_rejects_six_character_prefix(store: Path, cli: Cli) -> None:
    phase = seed(store, cli)
    phase.set_suite_policy("required")
    phase.suite_run(revision=phase.head[:6])
    assert phase.missing() == ["check-at-head:suite"]


def test_gate_head_evidence_suite_check_run_needs_the_check_name(phase: Phase) -> None:
    phase.set_suite_policy("required")
    phase.check_run(
        criterion=f"{PHASE}-other", subject=f"{PHASE}-other", evidence_kind="integration"
    )
    assert phase.missing() == ["check-at-head:suite"]


def test_relative_worktree_resolves_like_repo(store: Path, cli: Cli) -> None:
    phase = seed(store, cli, review=False, runner_check=False)
    worktree = phase.repo.parent / f"{phase.repo.name}-linked"
    git(phase.repo, "worktree", "add", "-q", str(worktree), "phase/x")
    head = git(worktree, "rev-parse", "HEAD").stdout.strip()
    phase.check_run(revision=head)
    phase.review(revision=head)
    relative = os.path.relpath(worktree, store)
    body = _landing(phase.repo, f"- Worktree: `{relative}`")
    record = next(
        r for r in json.loads(phase.cli("list", "--type", "score:phase").stdout)["records"]
    )
    result = phase.cli(
        "update",
        "--type",
        "score:phase",
        "--id",
        record["id"],
        "--body",
        body,
        "--expected-revision",
        record["revision"],
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert phase.term("reviewer-pass-at-head").holds
    _commit(worktree, "src/new.py")
    assert not phase.term("reviewer-pass-at-head").holds


def test_landing_parses_repo_and_worktree_lines() -> None:
    body = (
        "## Approach\n\nrepo: not this\n\n## Landing\n\n"
        "- Branch: `phase/x`\n"
        "- Repo: `/code/repo`\n"
        "- Worktree: `/code/repo/.worktrees/x`\n\n"
        "## Proof\n\nrepo: ignored\n"
    )
    spec = landing.parse_landing(body)
    assert spec.present
    assert spec.repo == "/code/repo"
    assert spec.worktree == "/code/repo/.worktrees/x"


def test_landing_is_absent_without_a_landing_section() -> None:
    spec = landing.parse_landing("## Approach\n\nrepo: `/code/repo`\n")
    assert not spec.present
    assert spec.repo == ""


def test_land_refuses_when_gate_fails_no_push(
    phase: Phase, capsys: pytest.CaptureFixture[str]
) -> None:
    _packet(phase)
    _review_repo_head(phase)
    phase.finding()
    assert cli_main(_land_args(phase)) == 5
    err = capsys.readouterr().err
    assert "reviewer-pass-at-head" in err
    assert "open human findings: review-gate-phase-spec-gap" in err


def test_land_refuses_with_each_missing_term_once(
    phase: Phase, capsys: pytest.CaptureFixture[str]
) -> None:
    _packet(phase)
    phase.create(
        "score:work-item",
        f"{PHASE}-open",
        {
            "title": "open",
            "phase": PHASE,
            "kind": "deliver",
            "assignee": "agent",
            "effort": EFFORT,
        },
        "## Description\n\nd",
    )
    assert cli_main(_land_args(phase)) == 5
    assert capsys.readouterr().err.count("work-items-done") == 1


def test_land_cwd_refuses_code_commit_after_review(
    store: Path, cli: Cli, capsys: pytest.CaptureFixture[str]
) -> None:
    phase = seed(store, cli, review=False, runner_check=False, prose_landing=True)
    _review_repo_head(phase)
    _commit(phase.repo, "src/new.py")
    _packet(phase)
    assert cli_main(_land_args(phase)) == 5
    err = capsys.readouterr().err
    assert "reviewer-pass-at-head" in err
    assert "src/new.py" in err


def test_gate_cwd_checks_that_head(store: Path, cli: Cli) -> None:
    phase = seed(store, cli, review=False, runner_check=False, prose_landing=True)
    _review_repo_head(phase)
    args = ["gate", PHASE, "--cwd", str(phase.repo)]
    assert _orchestra(store, *args).returncode == 0
    _commit(phase.repo, "src/new.py")
    result = _orchestra(store, *args)
    assert result.returncode == 1
    assert "reviewer-pass-at-head" in result.stdout
    assert "src/new.py" in result.stdout
    bare = _orchestra(store, "gate", PHASE)
    assert "does not resolve" in bare.stdout
    assert "src/new.py" not in bare.stdout


def test_gate_cwd_reads_suite_policy_from_that_worktree(store: Path, cli: Cli) -> None:
    phase = seed(store, cli, review=False, runner_check=False, prose_landing=True)
    _review_repo_head(phase)
    args = ["gate", PHASE, "--cwd", str(phase.repo), "--json"]
    write_policy(phase.repo, mode="smoke", command="true", gate="required")
    result = _orchestra(store, *args)
    assert result.returncode == 1
    assert json.loads(result.stdout)["missing"] == ["check-at-head:suite"]
    bare = _orchestra(store, "gate", PHASE, "--json")
    assert json.loads(bare.stdout)["missing"] == ["plan-block-obligations-at-head"]
    write_policy(phase.repo)
    phase.set_suite_policy("required")
    assert _orchestra(store, *args).returncode == 0
    assert _orchestra(store, "gate", PHASE).returncode == 1


def test_land_exits_2_for_an_unknown_phase(
    phase: Phase, capsys: pytest.CaptureFixture[str]
) -> None:
    args = _land_args(phase)
    args[2] = "no-such-phase"
    assert cli_main(args) == 2
    assert "not found" in capsys.readouterr().err


GOLDEN = Path(__file__).resolve().parent.parent / "fixtures" / "gate_terms_main.json"
R10_PHASE = "r10-phase"
R10_EFFORT = "r10-effort"
R10_OTHER_EFFORT = "r10-other"


class _Clock:
    def __init__(self) -> None:
        self.ticks = 0

    def __call__(self) -> str:
        self.ticks += 1
        return f"2030-01-01T00:{self.ticks // 60:02d}:{self.ticks % 60:02d}+00:00"


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    ticking = _Clock()
    monkeypatch.setattr("orchestra.canon.record.now", ticking)
    monkeypatch.setattr("orchestra.canon.project.now", ticking)
    yield


def _r10_project(root: Path) -> Project:
    project = make_project(root)
    write_policy(root)
    for effort in (R10_EFFORT, R10_OTHER_EFFORT):
        create(project, "score:effort", effort, {"goal": "g", "kind": "deliver"})
    create(
        project,
        "score:phase",
        R10_PHASE,
        {"title": "p", "ordinal": 1, "effort": R10_EFFORT},
        "## Problem\n\nText.\n\n## Approach\n\nText.\n\n## Exit criteria\n\nText.\n\n## Landing\n",
    )
    return project


def _r10_gate_store(root: Path) -> Project:
    return _r10_project(root)


def _r10_snapshot(root: Path) -> list[dict[str, object]]:
    terms = gate.gate_terms(open_store(root), R10_PHASE)
    families = [term.name.partition(":")[0] for term in terms]
    ordered = sorted(
        zip(terms, families, strict=True),
        key=lambda pair: (families.index(pair[1]), pair[0].name),
    )
    return [{"name": term.name, "holds": term.holds, "detail": term.detail} for term, _ in ordered]


def test_r10_gate_terms_equal_the_golden_terms(tmp_path: Path, clock: None) -> None:
    _r10_gate_store(tmp_path)

    assert _r10_snapshot(tmp_path) == json.loads(GOLDEN.read_text())


def test_gate_blocks_pinned_standing_constraint_and_ignores_surface_and_advise(
    store: Path, cli: Cli
) -> None:
    from orchestra.canon.sections import body_sections
    from orchestra.conductor.verification.standing_constraints import criterion_id
    from orchestra.score.planning.blueprint import compute_contract_sha256

    phase = seed(store, cli, review=False, runner_check=False)
    policy_path = phase.repo / "orchestra.toml"
    policy_path.write_text(
        policy_path.read_text(encoding="utf-8")
        + '\n[checks.human-note]\nkind = "human"\ncommand = "true"\ndisposition = "surface"\n'
        + '[checks.advisory-lint]\nkind = "static"\ncommand = "false"\ndisposition = "advise"\n'
        + '[levels.extra]\ntrigger = "phase-verify"\nbudget = 60\nchecks = ["human-note", "advisory-lint"]\n',
        encoding="utf-8",
    )
    git(phase.repo, "add", "orchestra.toml")
    git(phase.repo, "commit", "-qm", "add surface and advise checks")
    constraint = phase.create(
        "score:standing-constraint",
        "no-eval",
        {"area": "core", "rule": "Forbid eval.", "check": "true"},
        "## Basis\n\nSafety.\n",
    )
    bp_body = "## Contract\n\n- **R1:** Keep core clean.\n\n## Implementation Plan\n\nDo it.\n"
    phase.create(
        "score:blueprint",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "domain": "api-data",
            "requirements": ["R1"],
            "standing_constraints": [constraint["id"]],
            "template_version": 1,
            "contract_sha256": compute_contract_sha256(body_sections(bp_body)["Contract"]),
        },
        bp_body,
    )
    head = _green_worktree(phase)

    missing = [t.name for t in gate.missing_terms(gate.gate_terms(open_store(phase.store), PHASE))]
    assert missing == ["inv:no-eval"]

    phase.create(
        "tuner:check-run",
        f"{PHASE}-no-eval",
        {
            "phase": PHASE,
            "effort": EFFORT,
            "criterion_id": criterion_id(constraint["id"]),
            "revision": head,
            "result": "pass",
            "method": "check",
            "signed_by": "",
            "runner": "orchestra",
        },
    )
    terms = gate.gate_terms(open_store(phase.store), PHASE)
    assert gate.missing_terms(terms) == []
    names = {t.name for t in terms}
    assert "check-at-head:human-note" not in names
    assert "check-at-head:advisory-lint" not in names
    assert not any(n.startswith("domain:") for n in names)


def test_gate_blocks_failed_requirement_even_when_shared_checks_pass(store: Path, cli: Cli) -> None:
    from orchestra.canon.sections import body_sections
    from orchestra.score.planning.blueprint import compute_contract_sha256

    phase = seed(store, cli, review=False, runner_check=False)
    bp_body = "## Contract\n\n- **R1:** Must hold.\n\n## Implementation Plan\n\nBuild.\n"
    phase.create(
        "score:blueprint",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "domain": "general",
            "requirements": ["R1"],
            "standing_constraints": [],
            "template_version": 1,
            "contract_sha256": compute_contract_sha256(body_sections(bp_body)["Contract"]),
        },
        bp_body,
    )
    head = _green_worktree(phase)
    phase.create(
        "tuner:check-run",
        "R1",
        {
            "phase": PHASE,
            "effort": EFFORT,
            "criterion_id": "R1",
            "revision": head,
            "result": "fail",
            "method": "check",
            "signed_by": "",
            "runner": "orchestra",
        },
    )

    missing = [t.name for t in gate.missing_terms(gate.gate_terms(open_store(phase.store), PHASE))]
    assert missing == ["req:R1"]
