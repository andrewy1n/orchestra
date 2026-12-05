"""Tests for parallel repair rounds, failure clustering, and the convergence circuit breaker."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort
from interfaces.interfaces_support import invoke

from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject
from orchestra.conductor.landing.repair_round import (
    RepairFailure,
    RepairRoundError,
    cluster_failures,
    end_repair_round,
    evaluate_circuit_breaker,
    repair_branch,
    repair_worktree,
    start_repair_round,
)
from orchestra.conductor.phases.progress import close
from orchestra.conductor.verification.repair_pass import phase_repair_passes
from orchestra.score.planning.blueprint import compute_contract_sha256

EFFORT = "alpha"
PHASE = "p52-repair"


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def _commit_file(cwd: Path, relative: str, text: str, message: str) -> str:
    target = cwd / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    _git(cwd, "add", relative)
    _git(cwd, "commit", "-qm", message)
    return _git(cwd, "rev-parse", "HEAD")


def _seed_phase_repo(tmp_path: Path) -> tuple[Project, Path, Path, str]:
    root = tmp_path / "repo"
    root.mkdir()
    project = make_project(root)
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _commit_file(root, "src/a.py", "A = 1\n", "init a")
    _commit_file(root, "src/b.py", "B = 1\n", "init b")
    _git(root, "branch", "-M", "main")

    seed_effort(project, EFFORT, PHASE)
    phase = project.resolve("score:phase", PHASE)
    worktree = root / ".worktrees" / PHASE
    project.update(
        phase["id"],
        body=(
            "## Problem\n\np\n\n## Approach\n\na\n\n## Exit criteria\n\n- done\n\n## Landing\n\n"
            f"- Repo: `{root}`\n- Worktree: `{worktree}`\n"
            f"- Branch: `phase/{PHASE}`\n- Base: `main`\n"
        ),
    )
    contract = "R1: Keep src/a.py valid.\nR2: Keep src/b.py valid.\n"
    create(
        project,
        "score:blueprint",
        f"{PHASE}-blueprint",
        {
            "phase": PHASE,
            "effort": EFFORT,
            "domain": "general",
            "requirements": ["R1", "R2"],
            "artifacts": [],
            "standing_constraints": [],
            "protected_paths": [],
            "contract_sha256": compute_contract_sha256(contract),
        },
        f"## Contract\n\n{contract}\n## Implementation Plan\n\nFix a and b.\n",
    )
    _git(root, "branch", f"phase/{PHASE}", "main")
    (root / ".worktrees").mkdir(exist_ok=True)
    _git(root, "worktree", "add", "-q", str(worktree), f"phase/{PHASE}")
    head = _git(worktree, "rev-parse", "HEAD")
    return project, root, worktree, head


def _record_repair_pass(
    project: Project,
    round_number: int,
    *,
    fingerprints: list[str],
    outcome: str = "partial",
    lanes: list[str] | None = None,
) -> None:
    payload: JsonObject = {
        "phase": PHASE,
        "effort": EFFORT,
        "round": round_number,
        "base_revision": "a" * 40,
        "result_revision": "b" * 40,
        "failure_fingerprints": list(fingerprints),
        "addressed": [],
        "lanes": list(lanes) if lanes is not None else ["lane-1"],
        "commits": [],
        "outcome": outcome,
    }
    create(
        project,
        "conductor:repair-pass",
        f"{PHASE}-r{round_number}",
        payload,
        f"## Summary\n\nround {round_number}\n",
    )


def test_cluster_failures_splits_disjoint_and_merges_overlapping_files() -> None:
    failures = (
        RepairFailure(
            "f1", "check", "fail 1", files=("src/a.py", "src/shared.py"), requirements=("R1",)
        ),
        RepairFailure(
            "f2", "finding", "fail 2", files=("src/shared.py", "src/c.py"), requirements=("R2",)
        ),
        RepairFailure("f3", "check", "fail 3", files=("src/b.py",), requirements=("R3",)),
    )
    lanes = cluster_failures(failures)
    assert len(lanes) == 2
    assert lanes[0].name == "lane-1"
    assert lanes[0].files == ("src/a.py", "src/c.py", "src/shared.py")
    assert lanes[0].requirements == ("R1", "R2")
    assert [item.fingerprint for item in lanes[0].failures] == ["f1", "f2"]
    assert lanes[1].name == "lane-2"
    assert lanes[1].files == ("src/b.py",)
    assert lanes[1].requirements == ("R3",)
    assert [item.fingerprint for item in lanes[1].failures] == ["f3"]


def test_cluster_failures_falls_back_to_single_lane_when_any_failure_lacks_files() -> None:
    failures = (
        RepairFailure("f1", "check", "fail 1", files=("src/a.py",)),
        RepairFailure("f2", "finding", "global failure", files=()),
    )
    lanes = cluster_failures(failures)
    assert len(lanes) == 1
    assert lanes[0].name == "lane-1"
    assert lanes[0].files == ("src/a.py",)
    assert [item.fingerprint for item in lanes[0].failures] == ["f1", "f2"]


def test_circuit_breaker_trips_on_max_rounds_non_shrinking_and_contract_contradiction(
    tmp_path: Path,
) -> None:
    project, _root, _tree, _head = _seed_phase_repo(tmp_path)

    # Contract contradiction trips immediately even on round 1.
    contradicted = evaluate_circuit_breaker((), ("f1",), contract_contradiction=True)
    assert contradicted.tripped
    assert contradicted.outcome == "contract-contradiction"

    # Round 1 with 2 failures recorded; round 2 with 1 failure shrinks -> allowed.
    _record_repair_pass(project, 1, fingerprints=["f1", "f2"], outcome="partial")
    passes = phase_repair_passes(project.records(), PHASE)
    shrinking = evaluate_circuit_breaker(passes, ("f1",), max_rounds=3)
    assert not shrinking.tripped

    # Round 2 with 2 failures (same count, non-shrinking) -> trips stalled.
    non_shrinking = evaluate_circuit_breaker(passes, ("f1", "f3"), max_rounds=3)
    assert non_shrinking.tripped
    assert non_shrinking.outcome == "stalled"
    assert "did not shrink" in non_shrinking.reason

    # Reaching max_rounds -> trips stalled.
    _record_repair_pass(project, 2, fingerprints=["f1"], outcome="partial")
    _record_repair_pass(project, 3, fingerprints=["f1"], outcome="partial")
    passes = phase_repair_passes(project.records(), PHASE)
    maxed = evaluate_circuit_breaker(passes, ("f0",), max_rounds=3)
    assert maxed.tripped
    assert maxed.outcome == "stalled"
    assert "max repair rounds" in maxed.reason


def test_parallel_multi_lane_round_merges_disjoint_commits_and_records_one_pass(
    tmp_path: Path,
) -> None:
    project, root, worktree, base_head = _seed_phase_repo(tmp_path)
    failures = (
        RepairFailure("test_a", "check", "a broken", files=("src/a.py",), requirements=("R1",)),
        RepairFailure("test_b", "check", "b broken", files=("src/b.py",), requirements=("R2",)),
    )

    started = start_repair_round(
        project,
        root,
        PHASE,
        architecture_context=lambda _r, _p: ("", frozenset()),
        failures=failures,
    )
    assert not started.breaker.tripped
    assert started.round_number == 1
    assert started.base_revision == base_head
    assert len(started.lanes) == 2

    lane1, lane2 = started.lanes
    assert Path(lane1.write_root) != worktree
    assert Path(lane2.write_root) != worktree
    assert lane1.branch == repair_branch(PHASE, 1, "lane-1")
    assert lane2.branch == repair_branch(PHASE, 1, "lane-2")
    assert "src/a.py" in lane1.brief
    assert "src/b.py" in lane2.brief

    # Each parallel lane commits to its own disjoint file.
    _commit_file(Path(lane1.write_root), "src/a.py", "A = 2\n", "fix a")
    _commit_file(Path(lane2.write_root), "src/b.py", "B = 2\n", "fix b")

    ended = end_repair_round(
        project,
        root,
        PHASE,
        round_number=1,
        base_revision=base_head,
        lanes=("lane-1", "lane-2"),
        failure_fingerprints=("test_a", "test_b"),
        addressed=("test_a", "test_b"),
        summary="Fixed both disjoint lanes",
    )
    assert ended.outcome == "repaired"
    assert ended.conflict_lane == ""
    assert ended.merged_lanes == ("lane-1", "lane-2")
    assert (worktree / "src/a.py").read_text(encoding="utf-8") == "A = 2\n"
    assert (worktree / "src/b.py").read_text(encoding="utf-8") == "B = 2\n"
    assert not Path(lane1.write_root).exists()
    assert not Path(lane2.write_root).exists()
    assert _git(root, "branch", "--list", f"repair/{PHASE}/*") == ""

    passes = phase_repair_passes(project.records(), PHASE)
    assert len(passes) == 1
    assert passes[0].round == 1
    assert passes[0].lanes == ("lane-1", "lane-2")
    assert passes[0].outcome == "repaired"


def test_parallel_lane_merge_conflict_aborts_without_continuity_question_and_records_partial(
    tmp_path: Path,
) -> None:
    project, root, worktree, base_head = _seed_phase_repo(tmp_path)
    failures = (
        RepairFailure("test_a", "check", "a broken", files=("src/a.py",)),
        RepairFailure("test_b", "check", "b broken", files=("src/b.py",)),
    )
    started = start_repair_round(
        project,
        root,
        PHASE,
        architecture_context=lambda _r, _p: ("", frozenset()),
        failures=failures,
    )
    lane1, lane2 = started.lanes

    # Both lanes edit src/a.py conflictingly.
    _commit_file(Path(lane1.write_root), "src/a.py", "A = 10\n", "lane 1 edits a")
    _commit_file(Path(lane2.write_root), "src/a.py", "A = 20\n", "lane 2 conflicts on a")

    ended = end_repair_round(
        project,
        root,
        PHASE,
        round_number=1,
        base_revision=base_head,
        lanes=("lane-1", "lane-2"),
        failure_fingerprints=("test_a", "test_b"),
        summary="Attempted parallel fix",
    )
    assert ended.conflict_lane == "lane-2"
    assert ended.merged_lanes == ("lane-1",)
    assert ended.outcome == "partial"
    assert _git(worktree, "status", "--porcelain") == ""
    assert not Path(lane1.write_root).exists()
    assert not Path(lane2.write_root).exists()
    questions = [r for r in project.records() if r["record_type"] == "score:continuity-question"]
    assert questions == []
    passes = phase_repair_passes(project.records(), PHASE)
    assert len(passes) == 1
    assert passes[0].outcome == "partial"


def test_repair_cli_plan_start_end_and_breaker_exit_code(tmp_path: Path) -> None:
    project, root, _worktree, base_head = _seed_phase_repo(tmp_path)
    failures_file = tmp_path / "failures.json"
    failures_file.write_text(
        json.dumps([{"fingerprint": "f1", "summary": "fail 1", "files": ["src/a.py"]}]),
        encoding="utf-8",
    )

    planned = invoke(
        "orchestra",
        ["repair", "plan", "--phase", PHASE, "--failures-file", str(failures_file), "--json"],
        root,
    )
    assert planned.code == 0, planned.err
    plan_data = json.loads(planned.out)
    assert plan_data["round"] == 1
    assert plan_data["tripped"] is False
    assert len(plan_data["lanes"]) == 1

    # Trip breaker via --contract-contradiction -> exit 1 and no Canon writes.
    before_ids = {r["id"] for r in project.records()}
    tripped = invoke(
        "orchestra",
        [
            "repair",
            "plan",
            "--phase",
            PHASE,
            "--failures-file",
            str(failures_file),
            "--contract-contradiction",
            "--json",
        ],
        root,
    )
    assert tripped.code == 1
    assert json.loads(tripped.out)["outcome"] == "contract-contradiction"
    assert {r["id"] for r in project.records()} == before_ids

    # End round via CLI writes one conductor:repair-pass.
    ended = invoke(
        "orchestra",
        [
            "repair",
            "end",
            "--phase",
            PHASE,
            "--round",
            "1",
            "--base-revision",
            base_head,
            "--lane",
            "lane-1",
            "--fingerprint",
            "f1",
            "--addressed",
            "f1",
            "--summary",
            "repaired via CLI",
            "--json",
        ],
        root,
    )
    assert ended.code == 0, ended.err
    assert json.loads(ended.out)["outcome"] == "repaired"
    assert len(phase_repair_passes(project.records(), PHASE)) == 1


def test_close_cleans_up_leftover_repair_worktrees_and_branches(tmp_path: Path) -> None:
    project, root, worktree, head = _seed_phase_repo(tmp_path)
    branch = repair_branch(PHASE, 1, "lane-1")
    tree = repair_worktree(
        close.phase_place(
            close._current_phase(project, PHASE),
            root,
        ),
        PHASE,
        1,
        "lane-1",
    )
    _git(root, "branch", branch, head)
    _git(root, "worktree", "add", "-q", str(tree), branch)
    create(
        project,
        "conductor:landing",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "number": 12,
            "url": "https://github.com/o/r/pull/12",
            "head_sha": head,
            "result": "success",
        },
    )

    class _Merged:
        def pull_request_state(self, number: int) -> tuple[str, str]:
            assert number == 12
            return ("MERGED", head)

    result = close.close_phase(project, root, PHASE, _Merged(), cwd=root)
    assert result.ready, result.refusals
    assert not tree.exists()
    assert not worktree.exists()
    assert _git(root, "branch", "--list", f"repair/{PHASE}/*") == ""


def test_end_repair_round_refuses_missing_lane_branch_without_a_repair_pass(
    tmp_path: Path,
) -> None:
    project, root, worktree, base_head = _seed_phase_repo(tmp_path)
    present = repair_branch(PHASE, 1, "lane-1")
    missing = repair_branch(PHASE, 1, "lane-2")
    _git(root, "branch", present, base_head)

    with pytest.raises(RepairRoundError, match=f"repair lane branch {missing!r} not found"):
        end_repair_round(
            project,
            root,
            PHASE,
            round_number=1,
            base_revision=base_head,
            lanes=("lane-1", "lane-2"),
            failure_fingerprints=("test_a", "test_b"),
        )

    assert _git(root, "rev-parse", present) == base_head
    assert _git(root, "branch", "--list", missing) == ""
    assert _git(worktree, "rev-parse", "HEAD") == base_head
    assert phase_repair_passes(project.records(), PHASE) == []


def test_end_repair_round_refuses_divergent_lane_and_keeps_the_branch(tmp_path: Path) -> None:
    project, root, worktree, base_head = _seed_phase_repo(tmp_path)
    parent = _git(root, "rev-parse", f"{base_head}^")
    tree = _git(root, "rev-parse", f"{parent}^{{tree}}")
    divergent = _git(root, "commit-tree", tree, "-p", parent, "-m", "divergent lane")
    lane1 = repair_branch(PHASE, 1, "lane-1")
    lane2 = repair_branch(PHASE, 1, "lane-2")
    _git(root, "branch", lane1, base_head)
    _git(root, "branch", lane2, divergent)

    with pytest.raises(
        RepairRoundError,
        match=r"does not descend from .+; refusing to discard divergent lane commits",
    ):
        end_repair_round(
            project,
            root,
            PHASE,
            round_number=1,
            base_revision=base_head,
            lanes=("lane-1", "lane-2"),
            failure_fingerprints=("test_a", "test_b"),
        )

    assert _git(root, "rev-parse", lane1) == base_head
    assert _git(root, "rev-parse", lane2) == divergent
    assert _git(worktree, "rev-parse", "HEAD") == base_head
    assert phase_repair_passes(project.records(), PHASE) == []


def test_repair_plan_and_start_from_primary_checkout_scope_to_phase_head(
    tmp_path: Path,
) -> None:
    project, root, worktree, main_head = _seed_phase_repo(tmp_path)
    phase_head = _commit_file(worktree, "src/a.py", "A = 9\n", "phase moves ahead of main")
    assert phase_head != main_head
    assert _git(root, "rev-parse", "HEAD") == main_head

    def failing_run(subject: str, check: str, revision: str) -> None:
        create(
            project,
            "tuner:check-run",
            subject,
            {
                "criterion_id": subject,
                "check": check,
                "revision": revision,
                "result": "fail",
                "effort": EFFORT,
                "method": "check",
                "signed_by": "",
            },
        )

    # Store-collected failures stay scoped to the phase worktree HEAD, even from the primary checkout.
    failing_run(f"{PHASE}-stale", "stale-on-main", main_head)
    failing_run(f"{PHASE}-live", "live-on-phase", phase_head)

    planned = invoke("orchestra", ["repair", "plan", "--phase", PHASE, "--json"], root)
    started = invoke("orchestra", ["repair", "start", "--phase", PHASE, "--json"], root)
    assert planned.code == 0, planned.err
    assert started.code == 0, started.err
    plan_data = json.loads(planned.out)
    start_data = json.loads(started.out)

    assert plan_data["failure_fingerprints"] == ["check:live-on-phase"]
    assert plan_data["tripped"] is False
    assert start_data["base_revision"] == phase_head
    assert start_data["tripped"] is False
    assert start_data["round"] == plan_data["round"]

    def lane_shape(lane: JsonObject) -> tuple[object, ...]:
        return (lane["name"], lane["files"], lane["requirements"], lane["failure_fingerprints"])

    assert [lane_shape(lane) for lane in plan_data["lanes"]] == [
        lane_shape(lane) for lane in start_data["lanes"]
    ]
    assert plan_data["lanes"][0]["failure_fingerprints"] == ["check:live-on-phase"]
