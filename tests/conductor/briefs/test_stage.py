from __future__ import annotations

from pathlib import Path

from conductor_support import (
    EFFORT,
    PHASE,
    Cli,
    Phase,
    green_worktree,
    progress_of,
    ready_for_verify,
)
from conductor_support import seed as seed_phase
from conftest import git

from orchestra.canon.project import open_store
from orchestra.conductor.phases.progress.phase_progress import PhaseProgress


def seed(store: Path, cli: Cli, *, review: bool = True, runner_check: bool = True) -> Phase:
    phase = seed_phase(store, cli, review=review, runner_check=runner_check)
    ready_for_verify(phase)
    if review and runner_check:
        head = green_worktree(phase)
        phase.check_run(criterion="R1", revision=head)
    elif runner_check:
        phase.check_run(criterion="R1")
    return phase


def _worktree_head(phase: Phase) -> str:
    return git(phase.repo / ".worktrees" / PHASE, "rev-parse", "HEAD").stdout.strip()


def _progress(phase: Phase, phase_slug: str = PHASE) -> PhaseProgress:
    return progress_of(open_store(phase.store), phase_slug)


def _verify(phase: Phase) -> str:
    progress = _progress(phase)
    assert progress.current == "verify"
    return progress.reason


def _proof(phase: Phase, revision: str | None = None) -> None:
    phase.create(
        "conductor:proof-packet",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "revision": _worktree_head(phase) if revision is None else revision,
            "base": "main",
            "kind": "claims",
        },
        "## Summary\nl\n\n## Verified (Block)\nm\n\n## Surface (Human Eyes)\nnone\n\n## Advisory\nnone\n\n## Diff\nno tree change\n",
    )


def _landing(phase: Phase, result: str, head: str | None = None) -> None:
    phase.create(
        "conductor:landing",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "number": 7,
            "url": "https://github.com/o/r/pull/7",
            "head_sha": _worktree_head(phase) if head is None else head,
            "result": result,
        },
    )


def test_verify_stage_is_analyze_while_an_acceptance_has_no_check_run(
    store: Path, cli: Cli
) -> None:
    phase = seed(store, cli, runner_check=False, review=False)

    assert _verify(phase) == "analyze"


def test_verify_stage_is_reviewer_without_a_passing_review(store: Path, cli: Cli) -> None:
    phase = seed(store, cli, review=False)

    assert _verify(phase) == "reviewer"


def test_verify_stage_is_reviewer_when_the_latest_review_failed(store: Path, cli: Cli) -> None:
    phase = seed(store, cli)
    phase.review("fail", _worktree_head(phase))

    assert _verify(phase) == "reviewer"


def test_verify_stage_is_gate_while_a_gate_term_is_missing(store: Path, cli: Cli) -> None:
    phase = seed(store, cli)
    phase.set_suite_policy("required")

    assert _verify(phase) == "gate"


def test_verify_stage_is_proof_when_the_gate_holds_without_a_packet(store: Path, cli: Cli) -> None:
    phase = seed(store, cli)

    assert _verify(phase) == "proof"


def test_verify_stage_is_proof_when_the_packet_is_for_another_head(store: Path, cli: Cli) -> None:
    phase = seed(store, cli)
    _proof(phase, revision="b" * 40)

    assert _verify(phase) == "proof"


def test_verify_stage_is_none_when_every_stage_is_complete(store: Path, cli: Cli) -> None:
    phase = seed(store, cli)
    _proof(phase)

    assert _progress(phase).current != "verify"


def test_land_stage_is_land_after_a_failed_landing(store: Path, cli: Cli) -> None:
    phase = seed(store, cli)
    _proof(phase)
    _landing(phase, "fail")

    progress = _progress(phase)

    assert (progress.current, progress.reason) == ("land", "failed-landing")


def test_land_stage_is_land_without_a_landing_record(store: Path, cli: Cli) -> None:
    phase = seed(store, cli)
    _proof(phase)

    assert _progress(phase).current == "land"


def test_land_stage_is_land_when_the_landing_is_not_at_the_proof_head(
    store: Path, cli: Cli
) -> None:
    phase = seed(store, cli)
    _proof(phase)
    _landing(phase, "success", head="b" * 40)

    assert _progress(phase).current == "land"


def test_land_stage_is_close_after_a_successful_landing_at_the_proof_head(
    store: Path, cli: Cli
) -> None:
    phase = seed(store, cli)
    _proof(phase)
    _landing(phase, "success")

    assert _progress(phase).current == "close"
