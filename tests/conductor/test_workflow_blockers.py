from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from canon_support import create, make_project

from orchestra.canon.project import Project, open_store
from orchestra.canon.types import JsonValue, Record
from orchestra.canon.validation import ValidationError
from orchestra.conductor.landing import gate
from orchestra.conductor.phases.progress.phase_progress import _gates
from orchestra.conductor.tasks import wave
from orchestra.score.planning.phase import read_phase
from orchestra.score.workflow.workflow_blockers import (
    PhaseDependencyError,
    WorkflowBlockerError,
    phase_blockers,
)
from orchestra.tools import Git

EFFORT = "blocker-effort"


def _phase(project: Project, slug: str, ordinal: int, **extra: object) -> None:
    create(
        project,
        "score:phase",
        slug,
        {"title": slug, "ordinal": ordinal, "effort": EFFORT, **extra},
        "## Problem\n\nText.\n\n## Approach\n\nText.\n\n## Exit criteria\n\nText.\n\n## Landing\n",
    )
    Git(project.project_root).create_branch(f"phase/{slug}", "HEAD")


def _finding(project: Project, subject: str, *, phase: str | None = None) -> None:
    payload: dict[str, object] = {
        "claim": "A human decision is required.",
        "basis": "Evidence",
        "invalidated_when": "A human resolves it.",
        "effort": EFFORT,
        "needs": "human",
    }
    if phase is not None:
        payload["phase"] = phase
    create(project, "tuner:finding", subject, payload)


def _task(project: Project, phase: str, slug: str = "", *, needs: tuple[str, ...] = ()) -> None:
    create(
        project,
        "score:work-item",
        slug or f"task-{phase}",
        {
            "title": "Work",
            "phase": phase,
            "kind": "deliver",
            "assignee": "",
            "effort": EFFORT,
            "executor": "inline",
            "depends_on": list(needs),
        },
    )


def _repo(tmp_path: Path) -> tuple[Project, Path]:
    project = make_project(tmp_path)
    subprocess.run(
        ["git", "-C", str(tmp_path), "config", "user.email", "test@example.com"], check=True
    )
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.name", "Test"], check=True)
    (tmp_path / "orchestra.toml").write_text(
        '[verify.unit]\nrunner = ["python", "-m", "pytest", "{tests}", "--junitxml={report}"]\n\n'
    )
    create(project, "score:effort", EFFORT, {"goal": "Goal", "kind": "deliver"})
    return project, tmp_path


def test_independent_phase_remains_runnable(tmp_path: Path) -> None:
    project, repo = _repo(tmp_path)
    _phase(project, "blocked", 1)
    _phase(project, "independent", 2)
    _finding(project, "needs-answer", phase="blocked")
    _task(project, "blocked")
    _task(project, "independent")

    with pytest.raises(wave.WaveError, match="blocked"):
        wave.start(project, repo, "blocked")
    started = wave.start(project, repo, "independent")

    assert [task.task for task in started.tasks] == ["task-independent"]


def test_dependent_phase_waits_for_blocked_prerequisite(tmp_path: Path) -> None:
    project, repo = _repo(tmp_path)
    _phase(project, "blocked", 1)
    _phase(project, "independent", 2)
    _phase(project, "dependent", 3, depends_on=["blocked"])
    _finding(project, "needs-answer", phase="blocked")
    for phase in ("blocked", "independent", "dependent"):
        _task(project, phase)

    assert [task.task for task in wave.start(project, repo, "independent").tasks] == [
        "task-independent"
    ]
    with pytest.raises(wave.WaveError, match="needs-answer"):
        wave.start(project, repo, "dependent")


def test_task_question_holds_its_dependency_chain_and_phase_close(tmp_path: Path) -> None:
    project, repo = _repo(tmp_path)
    _phase(project, "one", 1)
    _task(project, "one", "hold")
    _task(project, "one", "dependent", needs=("hold",))
    _task(project, "one", "independent")
    task = project.resolve("score:work-item", "hold")
    task = project.update(task["id"], transition="in_progress")
    project.update(task["id"], transition="done")
    with pytest.raises(ValidationError, match="score:continuity-question"):
        create(
            project,
            "score:continuity-question",
            EFFORT,
            {"owner": "user", "blocking": True, "phase": "one", "scope": "task:hold"},
        )
    first = {item.task for item in wave.start(project, repo, "one").tasks}
    second = {item.task for item in wave.start(project, repo, "one").tasks}
    assert first | second == {"independent", "dependent"}
    wave.end(project, repo, "one")
    assert project.list("score:continuity-question") == []


def test_task_question_reports_a_task_in_the_wrong_phase(tmp_path: Path) -> None:
    project, repo = _repo(tmp_path)
    _phase(project, "one", 1)
    _phase(project, "two", 2)
    _task(project, "one")
    _task(project, "two")
    with pytest.raises(ValidationError, match="score:continuity-question"):
        create(
            project,
            "score:continuity-question",
            EFFORT,
            {"owner": "user", "blocking": True, "phase": "one", "scope": "task:task-two"},
        )

    assert [task.task for task in wave.start(project, repo, "one").tasks] == ["task-one"]
    assert [task.task for task in wave.start(project, repo, "two").tasks] == ["task-two"]


def test_task_question_reports_a_missing_phase(tmp_path: Path) -> None:
    project, repo = _repo(tmp_path)
    _phase(project, "one", 1)
    _task(project, "one")
    with pytest.raises(ValidationError, match="score:continuity-question"):
        create(
            project,
            "score:continuity-question",
            EFFORT,
            {"owner": "user", "blocking": True, "scope": "task:task-one"},
        )

    assert [task.task for task in wave.start(project, repo, "one").tasks] == ["task-one"]


def _review_pass(project: Project, phase: str, repo: Path) -> None:
    head = Git(repo).head()
    create(
        project,
        "tuner:check-run",
        f"{phase}-review",
        {
            "phase": "p",
            "criterion_id": f"{phase}-review",
            "revision": head,
            "result": "pass",
            "effort": EFFORT,
            "method": "review",
            "signed_by": "",
            "evidence_kind": "review",
        },
    )


def test_phase_owned_finding_blocks_only_its_phase(tmp_path: Path) -> None:
    project, store = _repo(tmp_path)
    _phase(project, "one", 1)
    _phase(project, "two", 2)
    _review_pass(project, "one", store)
    _review_pass(project, "two", store)
    _finding(project, "phase-question", phase="one")

    one = {term.name: term for term in gate.gate_terms(open_store(store), "one")}
    two = {term.name: term for term in gate.gate_terms(open_store(store), "two")}

    assert not one["reviewer-pass-at-head"].holds
    assert "phase-question" in one["reviewer-pass-at-head"].detail
    assert two["reviewer-pass-at-head"].holds
    assert [item.record["subject"] for item in phase_blockers(project.records(), "two")] == []


def test_r9_blocking_question_stays_ahead_of_a_later_finding(tmp_path: Path) -> None:
    project, _store = _repo(tmp_path)
    _phase(project, "one", 1)
    with pytest.raises(ValidationError, match="score:continuity-question"):
        create(
            project,
            "score:continuity-question",
            EFFORT,
            {"owner": "user", "blocking": True, "phase": "one", "scope": "all"},
        )
    _finding(project, "later-finding", phase="one")
    records = project.records()

    assert [item.record["subject"] for item in phase_blockers(records, "one")] == [
        "later-finding",
    ]
    phase = read_phase(
        next(
            record
            for record in records
            if record["record_type"] == "score:phase" and record["subject"] == "one"
        )
    )
    text = "human gate: " + ", ".join(item.subject for item in _gates(records, phase))
    assert text == "human gate: later-finding"


def test_unscoped_finding_blocks_entire_effort(tmp_path: Path) -> None:
    project, store = _repo(tmp_path)
    _phase(project, "one", 1)
    _phase(project, "two", 2)
    _review_pass(project, "one", store)
    _review_pass(project, "two", store)
    _finding(project, "effort-question")

    for phase in ("one", "two"):
        terms = {term.name: term for term in gate.gate_terms(open_store(store), phase)}
        assert not terms["reviewer-pass-at-head"].holds
        assert "effort-question" in terms["reviewer-pass-at-head"].detail
        assert [item.record["subject"] for item in phase_blockers(project.records(), phase)] == [
            "effort-question"
        ]


@pytest.mark.parametrize(
    ("depends_on", "message"),
    [
        ("two", "phase 'one' has invalid dependencies"),
        ([1], "phase 'one' has invalid dependencies"),
        (["missing"], "phase 'one' depends on unknown phase 'missing'"),
        (["two"], "phase 'one' depends on phase 'two' from another effort"),
    ],
)
def test_invalid_phase_dependencies_have_their_own_error(
    tmp_path: Path, depends_on: JsonValue, message: str
) -> None:
    project, _ = _repo(tmp_path)
    _phase(project, "one", 1)
    _phase(project, "two", 2)
    one: Record = project.resolve("score:phase", "one")
    two: Record = project.resolve("score:phase", "two")
    one["payload"]["depends_on"] = depends_on
    two["payload"]["effort"] = "another-effort"

    with pytest.raises(PhaseDependencyError) as raised:
        phase_blockers([one, two], "one")
    assert str(raised.value) == message


def test_missing_phase_has_the_plain_blocker_error() -> None:
    with pytest.raises(WorkflowBlockerError, match="phase 'missing' not found") as raised:
        phase_blockers([], "missing")
    assert type(raised.value) is WorkflowBlockerError
