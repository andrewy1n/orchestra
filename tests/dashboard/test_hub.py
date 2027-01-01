from __future__ import annotations

import itertools
import sys
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import REPO_ROOT
from test_review_stage import EFFORT, _project_with_phases

sys.path.insert(0, str(REPO_ROOT))
from dashboard.backend.hub import HubItem, HubView, build_hub
from dashboard.backend.server import service
from orchestra.canon import record as record_module
from orchestra.canon.project import Project
from orchestra.conductor.phases.progress.phase_progress import STAGES, PhaseProgress, StageState
from orchestra.conductor.phases.progress.phase_progress import Stage as StageId
from orchestra.tools.github import GitHubPullRequest
from orchestra.views.read.phase import PhaseEvidence, PhaseRow
from orchestra.views.read.snapshot import BacklogItem, EffortView, NeedsYouItem, Snapshot
from orchestra.views.read.task import TaskRow

NOW = datetime(2026, 1, 10, 12, 0, tzinfo=UTC)


def _ago(**delta: float) -> datetime:
    return NOW - timedelta(**delta)


def _evidence(phase: str, stage: str) -> PhaseEvidence:
    return PhaseEvidence(
        phase=phase,
        weight="full",
        requirements=(),
        stage=stage,
        integration=None,
        release_ready=False,
        decisions=(),
        non_goals="",
    )


def _progress(current: StageId) -> PhaseProgress:
    position = STAGES.index(current)
    return PhaseProgress(
        tuple(
            StageState(stage, "done" if i < position else "current" if i == position else "pending")
            for i, stage in enumerate(STAGES)
        ),
        current,
        "",
        (),
    )


def _phase(
    subject: str,
    *,
    state: str = "in_progress",
    running: bool = False,
    age: timedelta = timedelta(hours=2),
    stage: StageId = "build",
) -> PhaseRow:
    return PhaseRow(
        subject=subject,
        title=f"Title {subject}",
        ordinal=1,
        state=state,
        done=0,
        total=1,
        evidence=_evidence(subject, stage),
        progress=_progress(stage),
        in_progress=("task-a",) if running else (),
        updated_at=NOW - age,
    )


def _need(
    item_id: str, *, effort: str = "alpha", age: timedelta = timedelta(hours=2)
) -> NeedsYouItem:
    return NeedsYouItem(
        kind="blueprint-review",
        id=item_id,
        effort=effort,
        title=f"Criteria {item_id}",
        text=f"Criterion {item_id}",
        prompt="Run `plan p1`.",
        href=f"#/phase/{effort}/{item_id}",
        updated_at=NOW - age,
    )


def _idea(item_id: str, *, status: str = "open", age: timedelta = timedelta(days=3)) -> BacklogItem:
    return BacklogItem(
        id=item_id,
        subject=item_id,
        effort="alpha",
        text=f"Idea {item_id}",
        kind="deliver",
        labels=(),
        area="",
        state="open",
        status=status,
        updated_at=NOW - age,
    )


def _effort(
    name: str,
    *,
    phases: list[PhaseRow] | None = None,
    needs: list[NeedsYouItem] | None = None,
    ideas: list[BacklogItem] | None = None,
    dormant: bool = False,
) -> EffortView:
    return EffortView(
        effort=name,
        goal="",
        phases=phases or [],
        tasks=[
            TaskRow(
                id=f"{phase.subject}-{subject}",
                subject=subject,
                title=subject,
                assignee="",
                phase=phase.subject,
                wave=0,
                status="running",
            )
            for phase in phases or []
            for subject in phase.in_progress
        ],
        needs_you=needs or [],
        backlog=ideas or [],
        status="dormant" if dormant else "live",
    )


def _snapshot(*efforts: EffortView) -> Snapshot:
    return Snapshot(efforts=list(efforts), token="t", generated_at=NOW)


def _subjects(items: list[HubItem]) -> list[str]:
    return [item.subject for item in items]


def _ids(items: list[NeedsYouItem]) -> list[str]:
    return [item.id for item in items]


def test_r2_lists_active_phases_across_live_efforts_with_step() -> None:
    snap = _snapshot(
        _effort("alpha", phases=[_phase("p1", stage="build"), _phase("p2", state="planned")]),
        _effort("beta", phases=[_phase("p3", stage="verify"), _phase("p4", state="done")]),
        _effort("gamma", phases=[_phase("p5")], dormant=True),
    )
    hub = build_hub(snap, NOW)
    assert isinstance(hub, HubView)
    assert sorted(_subjects(hub.active_phases)) == ["p1", "p3"]
    by_subject = {item.subject: item for item in hub.active_phases}
    assert by_subject["p1"].effort == "alpha"
    assert by_subject["p1"].title == "Title p1"
    assert by_subject["p1"].step == "build"
    assert by_subject["p3"].step == "verify"
    assert by_subject["p1"].href == "#/phase/alpha/p1"


def test_lists_the_project_item_and_the_items_of_finished_and_dormant_efforts() -> None:
    project = NeedsYouItem("ideas-to-triage", "ideas", "", "t", "x", "p", "#/ideas")
    snap = _snapshot(
        _effort("alpha", needs=[_need("n1")]),
        _effort("gamma", needs=[_need("n2", effort="gamma")], dormant=True),
    )
    snap.efforts.append(
        EffortView("delta", "", "finished", needs_you=[_need("n3", effort="delta")])
    )
    snap.project_needs = [project]

    hub = build_hub(snap, NOW)

    assert sorted(_ids(hub.needs_you)) == ["ideas", "n1", "n2", "n3"]
    assert hub.active_phases == []


def test_r5_work_next_holds_at_most_five_and_is_deterministic() -> None:
    phases = [_phase(f"p{i}", age=timedelta(hours=i + 1)) for i in range(4)]
    needs = [_need(f"n{i}", age=timedelta(hours=10 + i)) for i in range(7)]
    ideas = [_idea(f"i{i}", age=timedelta(days=2 + i)) for i in range(3)]
    snap = _snapshot(_effort("alpha", phases=phases, needs=needs, ideas=ideas))
    first = build_hub(snap, NOW)
    second = build_hub(snap, NOW)
    assert len(first.work_next) == 5
    assert _ids(first.work_next) == _ids(second.work_next)
    assert _ids(first.work_next) == ["n0", "n1", "n2", "n3", "n4"]


def test_r5_equal_recency_ties_break_by_effort_then_subject() -> None:
    same = timedelta(hours=1)
    snap = _snapshot(
        _effort("beta", phases=[_phase("b", age=same)]),
        _effort("alpha", phases=[_phase("z", age=same), _phase("a", age=same)]),
    )
    hub = build_hub(snap, NOW)
    assert [(i.effort, i.subject) for i in hub.active_phases] == [
        ("alpha", "a"),
        ("alpha", "z"),
        ("beta", "b"),
    ]


def test_r6_running_phase_ranks_first() -> None:
    snap = _snapshot(
        _effort(
            "alpha",
            phases=[
                _phase("idle", age=timedelta(minutes=1)),
                _phase("busy", running=True, age=timedelta(days=5)),
            ],
            needs=[_need("n1", age=timedelta(seconds=30))],
        )
    )
    hub = build_hub(snap, NOW)
    assert _subjects(hub.active_phases)[:1] == ["busy"]
    assert [item.running for item in hub.active_phases][:1] == [True]
    assert all(not item.running for item in hub.active_phases[1:])
    assert _ids(hub.work_next) == ["n1"]


def test_a_live_delivery_runs_and_its_old_draft_blockers_do_not_need_you() -> None:
    draft = NeedsYouItem(
        "draft-pr-blockers", "n1", "alpha", "t", "x", "p", "#/phase/alpha/p1", phase="p1"
    )
    snap = _snapshot(_effort("alpha", phases=[_phase("p1")], needs=[draft]))

    quiet = build_hub(snap, NOW)
    live = build_hub(replace(snap, live_phases=frozenset({"p1"})), NOW)

    assert (quiet.active_phases[0].running, _ids(quiet.needs_you)) == (False, ["n1"])
    assert (live.active_phases[0].running, _ids(live.needs_you)) == (True, [])


def test_r7_non_running_items_rank_newest_first() -> None:
    snap = _snapshot(
        _effort(
            "alpha",
            phases=[_phase("p-old", age=timedelta(days=2))],
            needs=[_need("n-new", age=timedelta(minutes=5))],
            ideas=[_idea("i-mid", age=timedelta(hours=9))],
        )
    )
    hub = build_hub(snap, NOW)
    assert _ids(hub.work_next) == ["n-new"]
    assert _subjects(hub.active_phases) == ["p-old"]


def test_r8_each_item_has_one_line_reason_naming_recency() -> None:
    snap = _snapshot(
        _effort(
            "alpha",
            phases=[
                _phase("busy", running=True),
                _phase("idle", age=timedelta(hours=2)),
            ],
            needs=[_need("n1", age=timedelta(hours=2))],
            ideas=[_idea("i1", age=timedelta(days=3))],
        )
    )
    hub = build_hub(snap, NOW)
    reasons = {item.subject: item.reason for item in hub.active_phases}
    assert reasons.get("busy") == "Running now"
    assert reasons.get("idle") == "Updated 2 hours ago"
    assert reasons and all(reason and "\n" not in reason for reason in reasons.values())


def test_r12_active_phases_use_running_then_recent_order() -> None:
    snap = _snapshot(
        _effort(
            "alpha",
            phases=[
                _phase("old", age=timedelta(days=4)),
                _phase("new", age=timedelta(minutes=10)),
                _phase("busy", running=True, age=timedelta(days=9)),
            ],
        )
    )
    hub = build_hub(snap, NOW)
    assert _subjects(hub.active_phases) == ["busy", "new", "old"]


@pytest.fixture
def ticking_clock(monkeypatch: pytest.MonkeyPatch) -> Callable[[], str]:
    ticks = itertools.count()

    def clock() -> str:
        return (datetime(2026, 1, 1, tzinfo=UTC) + timedelta(seconds=next(ticks))).isoformat()

    monkeypatch.setattr(record_module, "now", clock)
    return clock


def _suite_run(
    project: Project,
    phase: str,
    *,
    subject: str | None = None,
    evidence_kind: str = "integration",
    result: str = "pass",
    revision: str = "abcdef0123456789",
) -> None:
    project.create(
        record_type="tuner:check-run",
        subject=subject or f"{phase}-suite",
        payload={
            "phase": "p",
            "criterion_id": f"{phase}-suite",
            "revision": revision,
            "result": result,
            "effort": EFFORT,
            "method": "check",
            "signed_by": "",
            "evidence_kind": evidence_kind,
        },
        body="Suite.\n",
    )


def _suite_label(project: Project, phase: str) -> str:
    snapshot = service.Reader(project).snapshot()
    effort = next(item for item in snapshot.efforts if item.effort == EFFORT)
    return next(row.suite for row in effort.phases if row.subject == phase)


def test_head_evidence_suite_names_run_by_criterion_id(tmp_path: Path) -> None:
    project, _ = _project_with_phases(tmp_path, "p")
    _suite_run(project, "p", subject="unrelated")

    assert _suite_label(project, "p") == "suite ok@abcdef0"


def test_head_evidence_suite_ignores_other_evidence_kind(tmp_path: Path) -> None:
    project, _ = _project_with_phases(tmp_path, "p")
    _suite_run(project, "p", evidence_kind="unit")

    assert _suite_label(project, "p") == ""


def test_head_evidence_suite_keeps_legacy_tier2_display(tmp_path: Path) -> None:
    project, _ = _project_with_phases(tmp_path, "p")
    project.create(
        record_type="tuner:check-run",
        subject="p-tier2",
        payload={
            "phase": "p",
            "criterion_id": "p-tier2",
            "revision": "feedface00",
            "result": "pass",
            "effort": EFFORT,
            "method": "check",
            "signed_by": "",
            "evidence_kind": "integration",
        },
        body="Suite.\n",
    )

    assert _suite_label(project, "p") == "suite ok@feedfac"


def _milestone_project(
    tmp_path: Path, config: str = "", *, phases: tuple[str, ...] = ("one", "two")
) -> Project:
    from canon_support import make_project

    project = make_project(tmp_path / "repo")
    project.create(
        record_type="score:effort",
        subject="alpha",
        payload={"goal": "Ship alpha", "kind": "deliver"},
    )
    project.create(
        record_type="score:milestone",
        subject="launch",
        payload={"title": "Launch", "ordinal": 1, "effort": "alpha"},
        body="## Goal\n\nShip the launch.\n\n## Exit criteria\n\n- It works.\n",
    )
    for ordinal, name in enumerate(phases, 1):
        project.create(
            record_type="score:phase",
            subject=name,
            payload={
                "title": name.title(),
                "ordinal": ordinal,
                "effort": "alpha",
                "milestone": "launch",
            },
            body="## Problem\n\nP.\n\n## Approach\n\nA.\n\n## Exit criteria\n\nE.\n",
        )
    if config:
        from orchestra.tools.git import Git

        repo = project.project_root
        git = Git(repo)
        branch = git.text("rev-parse", "--abbrev-ref", "HEAD")
        git.text("checkout", "-q", "-b", "milestone/launch")
        (repo / "orchestra.toml").write_text(
            (repo / "orchestra.toml").read_text(encoding="utf-8") + config,
            encoding="utf-8",
        )
        git.text("add", "orchestra.toml")
        git.text("commit", "-qm", "Milestone policy")
        git.text("checkout", "-q", branch)
    return project


def _write_milestone_run(project: Project, result: dict[str, object] | None) -> None:
    import json

    from orchestra.conductor.agents.milestone_runs import LATEST_FILE, RUNS_DIR, milestone_dir

    directory = milestone_dir(project.project_root, "launch")
    run = directory / RUNS_DIR / "r1"
    run.mkdir(parents=True)
    (directory / LATEST_FILE).write_text('{"run_id": "r1"}', encoding="utf-8")
    if result is not None:
        (run / "result.json").write_text(json.dumps(result), encoding="utf-8")


def _hold_driver_lock(project: Project) -> int:
    import fcntl
    import os

    from orchestra.conductor.agents.milestone_runs import DRIVER_LOCK, milestone_dir

    path = milestone_dir(project.project_root, "launch") / DRIVER_LOCK
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return fd


def _add_phase(project: Project, subject: str, *, ordinal: int, done: bool = False) -> None:
    record = project.create(
        record_type="score:phase",
        subject=subject,
        payload={"title": subject.title(), "ordinal": ordinal, "effort": "alpha"},
        body="## Problem\n\nP.\n\n## Approach\n\nA.\n\n## Exit criteria\n\nE.\n",
    )
    if done:
        record = project.update(record["id"], transition="in_progress")
        project.update(record["id"], transition="done")


def _landing(project: Project, phase: str, number: int) -> None:
    project.create(
        record_type="conductor:landing",
        subject=phase,
        payload={
            "phase": phase,
            "effort": "alpha",
            "number": number,
            "url": f"https://github.com/o/r/pull/{number}",
            "head_sha": "abc",
            "result": "success",
        },
    )


def _merged_pull(number: int, phase: str) -> GitHubPullRequest:
    return GitHubPullRequest(
        number=number,
        url=f"https://github.com/o/r/pull/{number}",
        state="MERGED",
        is_draft=False,
        merged_at=NOW,
        head_branch=f"phase/{phase}",
        head_sha="abc",
        title=f"Merge {phase}",
        additions=1,
        deletions=1,
    )


def _phase_needs(project: Project) -> tuple[GitHubPullRequest, ...]:
    open_phase = project.resolve("score:phase", "one")
    project.update(open_phase["id"], transition="in_progress")
    _landing(project, "one", 7)
    merged_phase = project.resolve("score:phase", "two")
    project.update(
        merged_phase["id"],
        transition="in_progress",
        body=f"{merged_phase.get('body') or ''}\n## Landing\n",
    )
    _landing(project, "two", 8)
    return (_merged_pull(8, "two"),)


def test_r1_hub_lists_a_stopped_milestone_delivery_with_its_phases(tmp_path: Path) -> None:
    from orchestra.views.read.snapshot import load_work_snapshot

    project = _milestone_project(tmp_path)
    _write_milestone_run(project, {"result": "stopped", "detail": "The store locked."})
    hub = build_hub(load_work_snapshot(project, NOW), NOW)

    [delivery] = hub.milestone_deliveries
    assert (delivery.slug, delivery.title, delivery.effort) == ("launch", "Launch", "alpha")
    assert (delivery.state, delivery.detail) == ("stopped", "The store locked.")
    assert [
        (phase.subject, phase.title, phase.state, phase.ordinal) for phase in delivery.phases
    ] == [
        ("one", "One", "planned", 1),
        ("two", "Two", "planned", 2),
    ]


def test_r1_hub_marks_a_held_driver_lock_running(tmp_path: Path) -> None:
    import os

    from orchestra.views.read.snapshot import load_work_snapshot

    project = _milestone_project(tmp_path)
    fd = _hold_driver_lock(project)
    try:
        hub = build_hub(load_work_snapshot(project, NOW), NOW)
    finally:
        os.close(fd)
    [delivery] = hub.milestone_deliveries
    assert (delivery.state, delivery.detail) == ("running", "")


def test_r1_a_done_milestone_has_no_delivery_entry(tmp_path: Path) -> None:
    from orchestra.views.read.snapshot import load_work_snapshot

    project = _milestone_project(tmp_path)
    for name in ("one", "two"):
        phase = project.resolve("score:phase", name)
        project.update(phase["id"], transition="in_progress")
        project.update(phase["id"], transition="done")
    _write_milestone_run(project, {"result": "stopped", "detail": "x"})
    hub = build_hub(load_work_snapshot(project, NOW), NOW)
    assert hub.milestone_deliveries == []


def test_r2_hub_lists_planned_milestones_with_blueprints_newest_first(
    tmp_path: Path, ticking_clock: Callable[[], str]
) -> None:
    from orchestra.views.read.snapshot import load_work_snapshot

    project = _milestone_project(tmp_path)
    blueprint = {
        "phase": "two",
        "effort": "alpha",
        "domain": "general",
        "requirements": ["R1"],
        "contract_sha256": "sha256:" + "a" * 64,
        "template_version": 1,
    }
    project.create(
        record_type="score:blueprint",
        subject="bp-two",
        payload=blueprint,
        body="## Contract\n\nR1: Works.\n\n## Implementation Plan\n\nDo it.\n",
    )
    project.create(
        record_type="score:milestone",
        subject="second",
        payload={"title": "Second", "ordinal": 2, "effort": "alpha"},
        body="## Goal\n\nShip the second.\n\n## Exit criteria\n\n- It works.\n",
    )
    hub = build_hub(load_work_snapshot(project, NOW), NOW)
    assert [row.slug for row in hub.planned_milestones] == ["second", "launch"]
    planned = next(row for row in hub.planned_milestones if row.slug == "launch")
    assert (planned.slug, planned.title, planned.effort) == ("launch", "Launch", "alpha")
    assert planned.goal == "Ship the launch."
    assert [(phase.subject, phase.plan_ready, phase.ordinal) for phase in planned.phases] == [
        ("one", False, 1),
        ("two", True, 2),
    ]
    assert planned.updated_at is not None


def test_r2_planned_milestone_filters_delivery_and_phase_in_progress(tmp_path: Path) -> None:
    from orchestra.views.read.snapshot import load_work_snapshot

    project = _milestone_project(tmp_path)
    phase = project.resolve("score:phase", "one")
    project.update(phase["id"], transition="in_progress")
    assert build_hub(load_work_snapshot(project, NOW), NOW).planned_milestones == []

    project = _milestone_project(tmp_path / "second")
    _write_milestone_run(project, {"result": "stopped", "detail": "x"})
    hub = build_hub(load_work_snapshot(project, NOW), NOW)
    assert [delivery.slug for delivery in hub.milestone_deliveries] == ["launch"]
    assert hub.planned_milestones == []


def test_r2_planned_milestone_with_no_phases_is_listed(tmp_path: Path) -> None:
    from orchestra.views.read.snapshot import load_work_snapshot

    project = _milestone_project(tmp_path, phases=())
    _add_phase(project, "later", ordinal=1)
    hub = build_hub(load_work_snapshot(project, NOW), NOW)
    [planned] = hub.planned_milestones
    assert (planned.slug, planned.phases) == ("launch", ())


def test_r2_planned_milestone_with_all_phases_done_is_hidden(tmp_path: Path) -> None:
    from orchestra.views.read.snapshot import load_work_snapshot

    project = _milestone_project(tmp_path)
    for name in ("one", "two"):
        phase = project.resolve("score:phase", name)
        project.update(phase["id"], transition="in_progress")
        project.update(phase["id"], transition="done")
    _add_phase(project, "later", ordinal=3)
    assert build_hub(load_work_snapshot(project, NOW), NOW).planned_milestones == []


def test_r2_planned_milestone_is_hidden_for_a_finished_effort(tmp_path: Path) -> None:
    from orchestra.views.read.snapshot import load_work_snapshot

    project = _milestone_project(tmp_path, phases=())
    _add_phase(project, "shipped", ordinal=1, done=True)
    assert build_hub(load_work_snapshot(project, NOW), NOW).planned_milestones == []


def test_r2_planned_milestone_is_hidden_for_a_dormant_effort(
    tmp_path: Path, ticking_clock: Callable[[], str]
) -> None:
    from orchestra.views.read.snapshot import load_work_snapshot

    project = _milestone_project(tmp_path, phases=())
    assert build_hub(load_work_snapshot(project, NOW), NOW).planned_milestones == []


@pytest.mark.parametrize(("policy", "waiting"), [("auto", False), ("human", True)])
def test_r3_running_milestone_hides_pull_request_needs(
    tmp_path: Path, policy: str, waiting: bool
) -> None:
    import os

    from orchestra.views.read.snapshot import load_work_snapshot

    project = _milestone_project(tmp_path, f'\n[land]\nmilestone = "{policy}"\n')
    pulls = _phase_needs(project)
    fd = _hold_driver_lock(project)
    try:
        hub = build_hub(load_work_snapshot(project, NOW, pull_requests=pulls), NOW)
    finally:
        os.close(fd)
    kinds = [item.kind for item in hub.needs_you]
    assert ("pr-awaiting-merge" in kinds) is waiting
    assert ("merged-awaiting-close" in kinds) is waiting


def test_r3_a_stopped_auto_milestone_keeps_the_pull_request_needs(tmp_path: Path) -> None:
    from orchestra.views.read.snapshot import load_work_snapshot

    project = _milestone_project(tmp_path, '\n[land]\nmilestone = "auto"\n')
    pulls = _phase_needs(project)
    _write_milestone_run(project, {"result": "stopped", "detail": "x"})
    hub = build_hub(load_work_snapshot(project, NOW, pull_requests=pulls), NOW)
    kinds = [item.kind for item in hub.needs_you]
    assert "pr-awaiting-merge" in kinds
    assert "merged-awaiting-close" in kinds


def test_r3_running_auto_milestone_reads_the_policy_without_a_local_branch(tmp_path: Path) -> None:
    import os

    from orchestra.tools.git import Git
    from orchestra.views.read.snapshot import load_work_snapshot

    project = _milestone_project(tmp_path, '\n[land]\nmilestone = "auto"\n')
    git = Git(project.project_root)
    tip = git.branch_tip("milestone/launch")
    assert tip is not None
    git.text("update-ref", "refs/remotes/origin/milestone/launch", tip)
    git.text("branch", "-D", "milestone/launch")
    pulls = _phase_needs(project)
    fd = _hold_driver_lock(project)
    try:
        hub = build_hub(load_work_snapshot(project, NOW, pull_requests=pulls), NOW)
    finally:
        os.close(fd)
    kinds = [item.kind for item in hub.needs_you]
    assert "pr-awaiting-merge" not in kinds
    assert "merged-awaiting-close" not in kinds


def test_r3_running_auto_milestone_reads_the_policy_before_the_branch_exists(
    tmp_path: Path,
) -> None:
    import os

    from orchestra.tools.git import Git
    from orchestra.views.read.snapshot import load_work_snapshot

    project = _milestone_project(tmp_path)
    repo = project.project_root
    git = Git(repo)
    (repo / "orchestra.toml").write_text(
        (repo / "orchestra.toml").read_text(encoding="utf-8") + '\n[land]\nmilestone = "auto"\n',
        encoding="utf-8",
    )
    git.text("add", "orchestra.toml")
    git.text("commit", "-qm", "Milestone policy")
    git.text("update-ref", "refs/remotes/origin/main", git.head())
    pulls = _phase_needs(project)
    fd = _hold_driver_lock(project)
    try:
        hub = build_hub(load_work_snapshot(project, NOW, pull_requests=pulls), NOW)
    finally:
        os.close(fd)
    kinds = [item.kind for item in hub.needs_you]
    assert "pr-awaiting-merge" not in kinds
    assert "merged-awaiting-close" not in kinds
