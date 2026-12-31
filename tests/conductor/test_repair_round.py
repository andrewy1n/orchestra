"""Tests for parallel repair rounds, failure clustering, and the convergence circuit breaker."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort

from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject
from orchestra.conductor.landing import repair_round
from orchestra.conductor.landing.repair_round import (
    PreservedLane,
    RepairFailure,
    RepairRoundError,
    cluster_failures,
    collect_store_failures,
    end_repair_round,
    evaluate_circuit_breaker,
    phase_head_revision,
    repair_branch,
    repair_worktree,
    start_repair_round,
)
from orchestra.conductor.landing.worktree_setup import WorktreeSetupError
from orchestra.conductor.phases.progress import close
from orchestra.conductor.verification.repair_pass import phase_repair_passes
from orchestra.config.project_config import load_project_config
from orchestra.score.planning.blueprint import compute_contract_sha256
from orchestra.tools.errors import ToolError
from tests.interfaces.interfaces_support import invoke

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
            f"- Branch: `phase/{PHASE}`\n- Base: `main`\n\n## Outcome\n\n### Deviations\n\nnone\n"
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
            "template_version": 1,
            "contract_sha256": compute_contract_sha256(contract),
        },
        f"## Contract\n\n{contract}\n## Implementation Plan\n\nFix a and b.\n",
    )
    (root / "orchestra.toml").write_text(
        (root / "orchestra.toml").read_text(encoding="utf-8")
        + '\n[checks.tests]\nkind = "dynamic"\ncommand = "true"\ndisposition = "block"\n'
        + '\n[checks.review]\nkind = "review"\nplugin = "review"\ndisposition = "block"\n'
        + '\n[checks.stale-on-main]\nkind = "dynamic"\ncommand = "true"\ndisposition = "block"\n'
        + '\n[checks.live-on-phase]\nkind = "dynamic"\ncommand = "true"\ndisposition = "block"\n',
        encoding="utf-8",
    )
    _git(root, "add", "orchestra.toml")
    _git(root, "commit", "-qm", "checks")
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


def test_circuit_breaker_trips_on_max_rounds_no_progress_and_contract_contradiction(
    tmp_path: Path,
) -> None:
    project, _root, _tree, _head = _seed_phase_repo(tmp_path)

    # Contract contradiction trips immediately even on round 1.
    contradicted = evaluate_circuit_breaker(
        (), ("f1",), review_checks=(), contract_contradiction=True
    )
    assert contradicted.tripped
    assert contradicted.outcome == "contract-contradiction"

    # Round 1 with 2 failures recorded; round 2 with 1 failure shrinks -> allowed.
    _record_repair_pass(project, 1, fingerprints=["f1", "f2"], outcome="partial")
    passes = phase_repair_passes(project.records(), PHASE)
    shrinking = evaluate_circuit_breaker(passes, ("f1",), review_checks=(), max_rounds=3)
    assert not shrinking.tripped

    # Round 1 fixed f2 and a new failure appeared at the same count -> allowed.
    replaced = evaluate_circuit_breaker(passes, ("f1", "f3"), review_checks=(), max_rounds=3)
    assert not replaced.tripped

    # Round 1 fixed neither of its failures -> trips stalled.
    stuck = evaluate_circuit_breaker(passes, ("f1", "f2", "f3"), review_checks=(), max_rounds=3)
    assert stuck.tripped
    assert stuck.outcome == "stalled"
    assert stuck.reason == "the last repair round fixed none of its 2 failures"

    # Reaching max_rounds -> trips stalled.
    _record_repair_pass(project, 2, fingerprints=["f1"], outcome="partial")
    _record_repair_pass(project, 3, fingerprints=["f1"], outcome="partial")
    passes = phase_repair_passes(project.records(), PHASE)
    maxed = evaluate_circuit_breaker(passes, ("f0",), review_checks=(), max_rounds=3)
    assert maxed.tripped
    assert maxed.outcome == "stalled"
    assert "max repair rounds" in maxed.reason


def test_circuit_breaker_allows_repair_after_a_resolved_contradiction(tmp_path: Path) -> None:
    project, _root, _tree, _head = _seed_phase_repo(tmp_path)
    _record_repair_pass(project, 1, fingerprints=["f1"], outcome="resolved")
    passes = phase_repair_passes(project.records(), PHASE)

    decision = evaluate_circuit_breaker(passes, ("f1",), review_checks=(), max_rounds=3)

    assert not decision.tripped
    assert decision.round_number == 2

    _record_repair_pass(project, 2, fingerprints=["f1"], outcome="partial")
    passes = phase_repair_passes(project.records(), PHASE)
    stuck = evaluate_circuit_breaker(passes, ("f1",), review_checks=(), max_rounds=3)

    assert stuck.tripped
    assert stuck.outcome == "stalled"
    assert stuck.reason == "the last repair round fixed none of its 1 failures"


@pytest.mark.parametrize(
    "error", [WorktreeSetupError("setup broke"), ToolError("git broke", ["git"], 1, "")]
)
def test_a_lane_worktree_error_stops_the_round(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    project, root, _worktree, _head = _seed_phase_repo(tmp_path)

    def fail(repo: Path, tree: Path, branch: str) -> None:
        raise error

    monkeypatch.setattr(repair_round, "add_worktree", fail)
    failures = (
        RepairFailure("test_a", "check", "a broken", files=("src/a.py",)),
        RepairFailure("test_b", "check", "b broken", files=("src/b.py",)),
    )

    with pytest.raises(RepairRoundError, match="broke"):
        start_repair_round(
            project,
            root,
            PHASE,
            architecture_context=lambda _r, _p: ("", frozenset()),
            failures=failures,
        )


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
    lane2_tip = _commit_file(
        Path(lane2.write_root), "src/a.py", "A = 20\n", "lane 2 conflicts on a"
    )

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
    assert ended.preserved_lanes == (
        PreservedLane(
            lane="lane-2",
            branch=lane2.branch,
            tip=lane2_tip,
            worktree=lane2.write_root,
        ),
    )
    assert _git(worktree, "status", "--porcelain") == ""
    assert (worktree / "src/a.py").read_text(encoding="utf-8") == "A = 10\n"
    assert not Path(lane1.write_root).exists()
    assert _git(root, "branch", "--list", lane1.branch) == ""
    assert Path(lane2.write_root).is_dir()
    assert _git(root, "rev-parse", lane2.branch) == lane2_tip
    assert (Path(lane2.write_root) / "src/a.py").read_text(encoding="utf-8") == "A = 20\n"
    questions = [r for r in project.records() if r["record_type"] == "score:continuity-question"]
    assert questions == []
    passes = phase_repair_passes(project.records(), PHASE)
    assert len(passes) == 1
    assert passes[0].outcome == "partial"
    assert lane2.branch in passes[0].summary
    assert lane2_tip in passes[0].summary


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
    ended_data = json.loads(ended.out)
    assert ended_data["outcome"] == "repaired"
    assert ended_data["preserved_lanes"] == []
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
                "phase": "p",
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
    failing_run(f"{PHASE}-stale-on-main", "stale-on-main", main_head)
    failing_run(f"{PHASE}-live-on-phase", "live-on-phase", phase_head)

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


def test_three_lane_conflict_preserves_conflict_and_unmerged_lanes(tmp_path: Path) -> None:
    project, root, worktree, base_head = _seed_phase_repo(tmp_path)
    failures = (
        RepairFailure("test_a", "check", "a broken", files=("src/a.py",)),
        RepairFailure("test_b", "check", "b broken", files=("src/b.py",)),
        RepairFailure("test_c", "check", "c broken", files=("src/c.py",)),
    )
    started = start_repair_round(
        project,
        root,
        PHASE,
        architecture_context=lambda _r, _p: ("", frozenset()),
        failures=failures,
    )
    assert [lane.name for lane in started.lanes] == ["lane-1", "lane-2", "lane-3"]
    lane1, lane2, lane3 = started.lanes
    _commit_file(Path(lane1.write_root), "src/a.py", "A = 10\n", "lane 1 edits a")
    lane2_tip = _commit_file(Path(lane2.write_root), "src/a.py", "A = 20\n", "lane 2 conflicts")
    lane3_tip = _commit_file(Path(lane3.write_root), "src/c.py", "C = 3\n", "lane 3 adds c")

    result = end_repair_round(
        project,
        root,
        PHASE,
        round_number=1,
        base_revision=base_head,
        lanes=("lane-1", "lane-2", "lane-3"),
        failure_fingerprints=("test_a", "test_b", "test_c"),
        summary="Lane 2 conflicted before lane 3 merged",
    )
    assert result.conflict_lane == "lane-2"
    assert result.merged_lanes == ("lane-1",)
    assert result.outcome == "partial"
    assert result.preserved_lanes == (
        PreservedLane("lane-2", lane2.branch, lane2_tip, lane2.write_root),
        PreservedLane("lane-3", lane3.branch, lane3_tip, lane3.write_root),
    )
    assert not Path(lane1.write_root).exists()
    assert _git(root, "branch", "--list", lane1.branch) == ""
    assert (worktree / "src/a.py").read_text(encoding="utf-8") == "A = 10\n"
    assert not (worktree / "src/c.py").exists()
    assert Path(lane2.write_root).is_dir()
    assert Path(lane3.write_root).is_dir()
    assert _git(root, "rev-parse", lane2.branch) == lane2_tip
    assert _git(root, "rev-parse", lane3.branch) == lane3_tip
    assert (Path(lane2.write_root) / "src/a.py").read_text(encoding="utf-8") == "A = 20\n"
    assert (Path(lane3.write_root) / "src/c.py").read_text(encoding="utf-8") == "C = 3\n"
    passes = phase_repair_passes(project.records(), PHASE)
    assert len(passes) == 1
    assert lane2.branch in passes[0].summary
    assert lane3.branch in passes[0].summary
    assert lane2_tip in passes[0].summary
    assert lane3_tip in passes[0].summary


def test_repair_end_json_emits_preserved_lanes(tmp_path: Path) -> None:
    project, root, _worktree, base_head = _seed_phase_repo(tmp_path)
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
    _commit_file(Path(lane1.write_root), "src/a.py", "A = 10\n", "lane 1 edits a")
    lane2_tip = _commit_file(Path(lane2.write_root), "src/a.py", "A = 20\n", "lane 2 conflicts")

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
            "--lane",
            "lane-2",
            "--fingerprint",
            "test_a",
            "--fingerprint",
            "test_b",
            "--json",
        ],
        root,
    )
    assert ended.code == 1, ended.err
    preserved = json.loads(ended.out)["preserved_lanes"]
    assert preserved == [
        {
            "lane": "lane-2",
            "branch": lane2.branch,
            "tip": lane2_tip,
            "worktree": lane2.write_root,
        }
    ]
    assert not Path(lane1.write_root).exists()
    assert Path(lane2.write_root).is_dir()
    assert _git(root, "rev-parse", lane2.branch) == lane2_tip
    passes = phase_repair_passes(project.records(), PHASE)
    assert lane2.branch in passes[0].summary
    assert lane2_tip in passes[0].summary


def test_repair_end_mentions_preserved_branches(tmp_path: Path) -> None:
    project, root, _worktree, base_head = _seed_phase_repo(tmp_path)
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
    _commit_file(Path(lane1.write_root), "src/a.py", "A = 10\n", "lane 1 edits a")
    _commit_file(Path(lane2.write_root), "src/a.py", "A = 20\n", "lane 2 conflicts")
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
            "--lane",
            "lane-2",
            "--fingerprint",
            "test_a",
            "--fingerprint",
            "test_b",
        ],
        root,
    )
    assert ended.code == 1, ended.err
    assert f"preserved branches: {lane2.branch}" in ended.out


def test_end_repair_round_requires_fingerprints_before_merging(tmp_path: Path) -> None:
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
    tip1 = _commit_file(Path(lane1.write_root), "src/a.py", "A = 2\n", "fix a")
    tip2 = _commit_file(Path(lane2.write_root), "src/b.py", "B = 2\n", "fix b")

    def end_with(fingerprints: tuple[str, ...]) -> None:
        end_repair_round(
            project,
            root,
            PHASE,
            round_number=1,
            base_revision=base_head,
            lanes=("lane-1", "lane-2"),
            failure_fingerprints=fingerprints,
        )

    with pytest.raises(ValueError, match="at least one failure fingerprint is required"):
        end_with(())
    with pytest.raises(ValueError, match="at least one failure fingerprint is required"):
        end_with(("  ", ""))
    assert _git(worktree, "rev-parse", "HEAD") == base_head
    assert _git(root, "rev-parse", lane1.branch) == tip1
    assert _git(root, "rev-parse", lane2.branch) == tip2
    assert Path(lane1.write_root).is_dir()
    assert Path(lane2.write_root).is_dir()
    assert (worktree / "src/a.py").read_text(encoding="utf-8") == "A = 1\n"
    assert phase_repair_passes(project.records(), PHASE) == []


def test_repair_end_cli_requires_fingerprint(tmp_path: Path) -> None:
    project, root, _worktree, base_head = _seed_phase_repo(tmp_path)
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
            "--json",
        ],
        root,
    )
    assert ended.code != 0
    assert phase_repair_passes(project.records(), PHASE) == []


def test_end_repair_round_rejects_skipped_and_duplicate_rounds(tmp_path: Path) -> None:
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
    tip1 = _commit_file(Path(lane1.write_root), "src/a.py", "A = 2\n", "fix a")
    tip2 = _commit_file(Path(lane2.write_root), "src/b.py", "B = 2\n", "fix b")

    with pytest.raises(RepairRoundError, match="expected repair round 1, got 2"):
        end_repair_round(
            project,
            root,
            PHASE,
            round_number=2,
            base_revision=base_head,
            lanes=("lane-1", "lane-2"),
            failure_fingerprints=("test_a", "test_b"),
        )
    assert _git(worktree, "rev-parse", "HEAD") == base_head
    assert _git(root, "rev-parse", lane1.branch) == tip1
    assert _git(root, "rev-parse", lane2.branch) == tip2
    assert Path(lane1.write_root).is_dir()
    assert Path(lane2.write_root).is_dir()
    assert phase_repair_passes(project.records(), PHASE) == []

    ended = end_repair_round(
        project,
        root,
        PHASE,
        round_number=1,
        base_revision=base_head,
        lanes=("lane-1", "lane-2"),
        failure_fingerprints=("test_a", "test_b"),
    )
    assert ended.outcome == "repaired"
    head_after = _git(worktree, "rev-parse", "HEAD")
    with pytest.raises(RepairRoundError, match="expected repair round 2, got 1"):
        end_repair_round(
            project,
            root,
            PHASE,
            round_number=1,
            base_revision=base_head,
            lanes=("lane-1",),
            failure_fingerprints=("test_a",),
        )
    assert _git(worktree, "rev-parse", "HEAD") == head_after
    assert len(phase_repair_passes(project.records(), PHASE)) == 1


def test_missing_phase_worktree_is_not_the_primary_checkout(tmp_path: Path) -> None:
    project, root, worktree, base_head = _seed_phase_repo(tmp_path)
    shutil.rmtree(worktree)
    message = "phase worktree does not exist"
    with pytest.raises(RepairRoundError, match=message):
        phase_head_revision(project.records(), root, PHASE)
    with pytest.raises(RepairRoundError, match=message):
        start_repair_round(
            project,
            root,
            PHASE,
            architecture_context=lambda _r, _p: ("", frozenset()),
            failures=(RepairFailure("f1", "check", "broken", files=("src/a.py",)),),
        )
    with pytest.raises(RepairRoundError, match=message):
        end_repair_round(
            project,
            root,
            PHASE,
            round_number=1,
            base_revision=base_head,
            lanes=("lane-1",),
            failure_fingerprints=("f1",),
        )
    planned = invoke("orchestra", ["repair", "plan", "--phase", PHASE, "--json"], root)
    assert planned.code != 0
    assert message in planned.err
    assert phase_repair_passes(project.records(), PHASE) == []

    failures_file = tmp_path / "failures.json"
    failures_file.write_text(
        json.dumps([{"fingerprint": "f1", "summary": "fail", "files": ["src/a.py"]}]),
        encoding="utf-8",
    )
    supplied = invoke(
        "orchestra",
        ["repair", "plan", "--phase", PHASE, "--failures-file", str(failures_file), "--json"],
        root,
    )
    assert supplied.code == 0, supplied.err
    assert json.loads(supplied.out)["failure_fingerprints"] == ["f1"]


def test_collect_store_failures_ignores_phase_prefix_and_unphased_effort_findings(
    tmp_path: Path,
) -> None:
    project, root, _tree, head = _seed_phase_repo(tmp_path)
    create(
        project,
        "score:phase",
        "stabilize",
        {"title": "Stabilize", "ordinal": 2, "effort": EFFORT},
    )
    create(
        project,
        "score:phase",
        "stabilize-loop-and-gate",
        {"title": "Loop", "ordinal": 3, "effort": EFFORT},
    )

    def check_run(subject: str, check: str) -> None:
        create(
            project,
            "tuner:check-run",
            subject,
            {
                "phase": "p",
                "criterion_id": subject,
                "check": check,
                "revision": head,
                "result": "fail",
                "effort": EFFORT,
                "method": "check",
                "signed_by": "",
            },
        )

    def finding(subject: str, phase: str | None) -> None:
        payload: JsonObject = {
            "claim": subject,
            "basis": "observed",
            "invalidated_when": "fixed",
            "effort": EFFORT,
            "needs": "repair",
        }
        if phase is not None:
            payload["phase"] = phase
        create(project, "tuner:finding", subject, payload)

    check_run("stabilize-loop-and-gate-tests", "tests")
    config = load_project_config(root)
    collided = collect_store_failures(project.records(), "stabilize", head=head, config=config)
    assert [item.fingerprint for item in collided if item.source == "check"] == []

    check_run("stabilize-tests", "tests")
    finding("effort-scoped", None)
    finding("other-phase", "stabilize-loop-and-gate")
    finding("phase-scoped", "stabilize")
    collected = collect_store_failures(project.records(), "stabilize", head=head, config=config)
    checks = [item.fingerprint for item in collected if item.source == "check"]
    findings = [item.fingerprint for item in collected if item.source == "finding"]
    assert checks == ["check:tests"]
    assert findings == ["finding:phase-scoped"]


def _finding(
    task: str,
    requirement: str,
    observed: str,
    blocking: str = "true",
    locations: str | None = "a.py:1",
) -> str:
    location_line = f"    locations: {locations}\n" if locations is not None else ""
    return (
        f"  - task: {task}\n    kind: behavior-bug\n    expected: it works\n"
        f"    observed: {observed}\n    severity: major\n    blocking: {blocking}\n"
        f"    requirement: {requirement}\n    trigger: any run\n    consequence: broken\n"
        f"{location_line}"
    )


def _record_review(
    project: Project,
    head: str,
    body: str,
    subject: str = PHASE,
    criterion: str = f"{PHASE}-review",
) -> None:
    create(
        project,
        "tuner:check-run",
        subject,
        {
            "criterion_id": criterion,
            "check": "review",
            "revision": head,
            "result": "fail",
            "effort": EFFORT,
            "phase": PHASE,
            "method": "review",
            "signed_by": "",
        },
        body,
    )


def _review(*findings: str) -> str:
    integration = (
        "integration:\n  interfaces: a\n  assumptions: b\n  invariants: c\n  conflicts: none\n"
    )
    return "verdict: NEEDS_WORK\nfindings:\n" + "".join(findings) + integration


def test_each_blocking_review_finding_is_its_own_failure(tmp_path: Path) -> None:
    project, root, _tree, head = _seed_phase_repo(tmp_path)
    _record_review(
        project,
        head,
        _review(
            _finding("a", "R1", "a is silent"),
            _finding("b", "R2", "b is silent"),
            _finding("c", "R2", "only a note", blocking="false"),
        ),
    )

    failures = collect_store_failures(
        project.records(), PHASE, head=head, config=load_project_config(root)
    )

    assert sorted(item.summary for item in failures) == ["a: a is silent", "b: b is silent"]
    assert len({item.fingerprint for item in failures}) == 2
    assert all(item.fingerprint.startswith("check:review:") for item in failures)


def test_a_review_named_only_by_its_criterion_enters_repair(tmp_path: Path) -> None:
    project, root, _tree, head = _seed_phase_repo(tmp_path)
    _record_review(project, head, _review(_finding("a", "R1", "a is silent")), "other-review")

    failures = collect_store_failures(
        project.records(), PHASE, head=head, config=load_project_config(root)
    )

    assert [item.summary for item in failures] == ["a: a is silent"]


def test_a_review_not_named_for_the_phase_does_not_enter_repair(tmp_path: Path) -> None:
    project, root, _tree, head = _seed_phase_repo(tmp_path)
    finding = _review(_finding("a", "R1", "a is silent"))
    _record_review(project, head, finding, f"{PHASE}:ad-hoc", "other-review")

    failures = collect_store_failures(
        project.records(), PHASE, head=head, config=load_project_config(root)
    )

    assert failures == ()


def test_a_review_finding_keeps_its_fingerprint_when_its_wording_changes(tmp_path: Path) -> None:
    project, _root, _tree, head = _seed_phase_repo(tmp_path)
    _record_review(project, head, _review(_finding("a", "R1", "a is silent")))
    config = load_project_config(_root)
    (first,) = collect_store_failures(project.records(), PHASE, head=head, config=config)
    _record_review(project, "c" * 40, _review(_finding("a", "R1", "a still says nothing")))

    (again,) = collect_store_failures(project.records(), PHASE, head="c" * 40, config=config)

    assert again.fingerprint == first.fingerprint


def test_a_recorded_review_with_an_unlocated_blocker_is_rejected(tmp_path: Path) -> None:
    project, root, _tree, head = _seed_phase_repo(tmp_path)
    _record_review(project, head, _review(_finding("a", "R1", "a is silent", locations=None)))

    with pytest.raises(ValueError, match="not canonical"):
        collect_store_failures(
            project.records(), PHASE, head=head, config=load_project_config(root)
        )


def test_an_outside_the_diff_check_failure_does_not_enter_repair(tmp_path: Path) -> None:
    project, root, _tree, head = _seed_phase_repo(tmp_path)
    create(
        project,
        "tuner:check-run",
        f"{PHASE}-tests",
        {
            "phase": PHASE,
            "criterion_id": f"{PHASE}-tests",
            "check": "tests",
            "revision": head,
            "result": "fail",
            "effort": EFFORT,
            "method": "check",
            "signed_by": "",
            "owner": "outside-the-diff",
        },
        "FAILED tests/test_app.py::test_app\n",
    )

    failures = collect_store_failures(
        project.records(), PHASE, head=head, config=load_project_config(root)
    )

    assert failures == ()


def test_an_advisory_check_failure_does_not_enter_repair(tmp_path: Path) -> None:
    from orchestra.config.project_config import load_project_config

    project, root, _tree, head = _seed_phase_repo(tmp_path)
    (root / "orchestra.toml").write_text(
        (root / "orchestra.toml").read_text(encoding="utf-8")
        + '\n[checks.meta-base-replay]\nkind = "dynamic"\n'
        + 'plugin = "meta-base-replay"\ndisposition = "advise"\n'
        + '\n[checks.types]\nkind = "static"\ncommand = "true"\ndisposition = "block"\n'
        + '\n[checks.meta-test-churn]\nkind = "static"\n'
        + 'plugin = "meta-test-churn"\ndisposition = "surface"\n',
        encoding="utf-8",
    )
    for check in ("meta-base-replay", "types", "meta-test-churn"):
        create(
            project,
            "tuner:check-run",
            f"{PHASE}-{check}",
            {
                "phase": PHASE,
                "criterion_id": f"{PHASE}-{check}",
                "check": check,
                "revision": head,
                "result": "fail",
                "effort": EFFORT,
                "method": "check",
                "signed_by": "",
            },
        )

    failures = collect_store_failures(
        project.records(), PHASE, head=head, config=load_project_config(root)
    )

    assert sorted(item.fingerprint for item in failures) == [
        "check:meta-test-churn",
        "check:types",
    ]


def test_a_failed_review_with_no_blocking_finding_is_one_failure(tmp_path: Path) -> None:
    project, _root, _tree, head = _seed_phase_repo(tmp_path)
    _record_review(project, head, "the reviewer said no")

    (failure,) = collect_store_failures(
        project.records(), PHASE, head=head, config=load_project_config(_root)
    )

    assert failure.fingerprint == "check:review"


@pytest.mark.parametrize(
    ("earlier", "current", "stopped_for"),
    [
        (["check:tests"], ["check:review:abc"], ""),
        (["check:review:abc"], ["check:tests"], ""),
        (["check:tests"], ["check:tests:new"], "checks and comments"),
        (["finding:comment:1:hash"], ["check:tests"], "checks and comments"),
        (["check:review:abc"], ["check:review:def"], "review findings"),
        (["check:review:abc", "check:tests"], ["check:review:def"], "review findings"),
        (["check:review:abc", "check:tests"], ["check:other"], "checks and comments"),
        (["check:tests"], ["check:review:abc", "check:other"], "checks and comments"),
    ],
)
def test_each_kind_of_failure_has_its_own_round_limit(
    tmp_path: Path, earlier: list[str], current: list[str], stopped_for: str
) -> None:
    project, _root, _tree, _head = _seed_phase_repo(tmp_path)
    for number in (1, 2, 3):
        _record_repair_pass(project, number, fingerprints=earlier)

    decision = evaluate_circuit_breaker(
        phase_repair_passes(project.records(), PHASE), current, review_checks={"review"}
    )

    assert decision.tripped is bool(stopped_for)
    if stopped_for:
        assert decision.outcome == "stalled"
        assert decision.reason == f"max repair rounds (3) reached for {stopped_for}"
