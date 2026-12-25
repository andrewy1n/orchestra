from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort
from conftest import git

from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.conductor.phases.progress.phase_progress import (
    STAGES,
    AcceptanceHold,
    ExecutionVerdict,
    HumanGateFact,
    PhaseFacts,
    PhaseProgress,
    PullRequestState,
    Readiness,
    Stage,
    TaskFact,
    VerifyFacts,
    assess,
    open_phase_progress,
)
from orchestra.score.planning.phase import read_phase
from orchestra.tools import Absent, BranchState, Merged, Unmerged
from orchestra.tools.github import GitHubPullRequest
from orchestra.views.read.stages import assess_phases

READY = Readiness(True)
OPEN_PHASES = pytest.mark.parametrize("blueprint", [True, False], ids=["blueprint", "old"])
BEFORE_MERGE: tuple[Stage, ...] = ("plan", "build", "verify", "land")


def _record() -> Record:
    return {
        "id": "rec-phase",
        "record_type": "score:phase",
        "subject": "ph",
        "payload": {"title": "Ph", "ordinal": 1, "effort": "ef"},
        "lifecycle_state": "in_progress",
        "relationships": {},
        "revision": "r1",
        "recorded_at": "2026-01-01T00:00:00Z",
        "body": "",
    }


def _landed(blueprint: bool, branch: BranchState | None = None) -> PhaseFacts:
    return PhaseFacts(
        phase=read_phase(_record()),
        lifecycle="in_progress",
        spec=READY,
        design=READY,
        tasks_review=READY,
        plan=READY,
        tasks=(TaskFact("t1", "done", ExecutionVerdict("pass", "pass")),),
        acceptances=() if blueprint else (AcceptanceHold("a1", True, True),),
        integration="not-required",
        verify=VerifyFacts(True, (), True),
        landing="landed",
        branch=branch if branch is not None else Unmerged("abc", 2),
        gates=(),
        prerequisites=(),
        blueprint=blueprint,
    )


def _open_at(stage: Stage, blueprint: bool) -> PhaseFacts:
    facts = _landed(blueprint)
    if stage == "plan":
        return replace(facts, plan=Readiness(False, "phase has no work-items"), verify=None)
    if stage == "build":
        return replace(facts, tasks=(TaskFact("t1", "in_progress", None),), verify=None)
    if stage == "verify":
        return replace(facts, verify=VerifyFacts(False, (), False))
    return replace(facts, landing="no-landing")


def _status(progress: PhaseProgress) -> dict[str, str]:
    return {state.stage: state.status for state in progress.stages}


def _expected(current: Stage) -> dict[str, str]:
    position = STAGES.index(current)
    return {
        stage: "done" if index < position else "current" if index == position else "pending"
        for index, stage in enumerate(STAGES)
    }


@OPEN_PHASES
@pytest.mark.parametrize("stage", BEFORE_MERGE)
@pytest.mark.parametrize("pull_request", [None, "unknown", "open", "draft", "closed"])
def test_an_unmerged_pull_request_leaves_an_earlier_open_stage_current(
    stage: Stage, pull_request: PullRequestState | None, blueprint: bool
) -> None:
    progress = assess(replace(_open_at(stage, blueprint), pull_request=pull_request))

    assert _status(progress) == _expected(stage)


@OPEN_PHASES
@pytest.mark.parametrize("stage", BEFORE_MERGE)
def test_a_merged_pull_request_makes_close_current_over_an_earlier_open_stage(
    stage: Stage, blueprint: bool
) -> None:
    progress = assess(replace(_open_at(stage, blueprint), pull_request="merged"))

    assert _status(progress) == _expected("close")
    assert progress.reason == "ready-to-close"


@OPEN_PHASES
@pytest.mark.parametrize("branch", [Unmerged("abc", 2), Merged("abc"), Absent()])
@pytest.mark.parametrize("pull_request", ["open", "draft"])
def test_an_open_pull_request_keeps_merge_current_whatever_the_local_branch_says(
    pull_request: PullRequestState, branch: BranchState, blueprint: bool
) -> None:
    progress = assess(replace(_landed(blueprint, branch), pull_request=pull_request))

    assert _status(progress) == _expected("merge")
    assert progress.reason == "awaiting-merge"


@OPEN_PHASES
def test_a_closed_unmerged_pull_request_keeps_merge_current(blueprint: bool) -> None:
    progress = assess(replace(_landed(blueprint, Absent()), pull_request="closed"))

    assert (progress.current, progress.reason) == ("merge", "pr-closed")


@OPEN_PHASES
@pytest.mark.parametrize("pull_request", [None, "unknown"])
@pytest.mark.parametrize(
    ("branch", "stage"),
    [(Unmerged("abc", 2), "merge"), (Merged("abc"), "close"), (Absent(), "close")],
)
def test_without_a_pull_request_state_the_local_branch_decides(
    pull_request: PullRequestState | None, branch: BranchState, stage: Stage, blueprint: bool
) -> None:
    progress = assess(replace(_landed(blueprint, branch), pull_request=pull_request))

    assert _status(progress) == _expected(stage)


def test_a_human_gate_still_blocks_a_phase_with_a_merged_pull_request() -> None:
    facts = replace(_landed(True), pull_request="merged", gates=(HumanGateFact("q"),))

    progress = assess(facts)

    assert (progress.current, _status(progress)["close"]) == ("close", "blocked")


@pytest.fixture
def project(tmp_path: Path) -> Project:
    project = make_project(tmp_path / "repo")
    git(project.project_root, "commit", "--allow-empty", "-qm", "base")
    seed_effort(project, "alpha")
    second = create(project, "score:phase", "p2", {"title": "Two", "ordinal": 2, "effort": "alpha"})
    project.update(second["id"], body=f"{second.get('body') or ''}\n\n## Landing\n")
    return project


def test_open_phase_progress_applies_each_pull_request_state_to_its_phase(
    project: Project,
) -> None:
    found = open_phase_progress(project, project.records(), pull_requests={"p1": "merged"})

    assert (found["p1"].current, found["p2"].current) == ("close", "plan")


def test_assess_phases_applies_each_pull_request_state_to_its_phase(project: Project) -> None:
    listed = GitHubPullRequest(
        7,
        "https://github.com/o/r/pull/7",
        "MERGED",
        False,
        None,
        "phase/p2",
        "abc",
        "feat: add filters",
        120,
        14,
    )
    create(
        project,
        "conductor:landing",
        "p2",
        {
            "phase": "p2",
            "effort": "alpha",
            "number": 7,
            "url": listed.url,
            "head_sha": "abc",
            "result": "success",
        },
    )

    found = assess_phases(project, project.records(), (listed,))

    assert (found["p1"].current, found["p2"].current) == ("plan", "close")
