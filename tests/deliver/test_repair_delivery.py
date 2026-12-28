from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from deliver_run_support import PHASE_CHECKS, REVIEW_PASS, Call, FakeRunner, start_run, write_tasks
from deliver_support import EFFORT, PHASE, git, make_world

from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject
from orchestra.canon.workspace import Workspace
from orchestra.conductor.agents.telemetry import read_run_state
from orchestra.conductor.landing import gate
from orchestra.conductor.verification.repair_proof import proof_runs
from orchestra.conductor.verification.repair_records import open_repair, sign_off
from orchestra.score.planning.repair import read_repair
from orchestra.stage.deliver import job, preflight
from orchestra.stage.deliver.build_loop import build
from orchestra.stage.deliver.verify_loop import verify
from orchestra.stage.ingest import Ingested
from tests.deliver.test_merge_loop_ci import (
    CONFIG,
    Pull,
    behave,
    drive,
    evidence,
    evidence_source,
    repository,
)

TEST = "tests/test_app.py::test_add"
RUNNER = [
    sys.executable,
    "-m",
    "pytest",
    "-p",
    "no:cacheprovider",
    "-o",
    "pythonpath=.",
    "-o",
    "junit_family=xunit1",
    "{tests}",
    "--junitxml={report}",
]
META = f"\n[verify.meta]\nrunner = {json.dumps(RUNNER)}\n"
BUG = "def add(a, b):\n    return a - b\n"
FIX = "def add(a, b):\n    return a + b\n"
WEAK_TEST = "from app import add\n\n\ndef test_add():\n    assert callable(add)\n"
GOOD_TEST = "from app import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n"
EXCEPTION = {"exception": "No repro", "exception_approved_by": "Pat"}


def _repair(project: Project, **fields: str) -> None:
    open_repair(
        project,
        "wrong-result",
        title="Wrong result",
        source="manual",
        observed="It returns zero.",
        expected="It returns one.",
        fields={"effort": EFFORT, **fields},
    )


def _link(project: Project) -> None:
    phase = project.resolve("score:phase", PHASE)
    project.update(phase["id"], payload={"repairs": ["wrong-result"]})


def _failed_run(project: Project) -> str:
    payload: JsonObject = {
        "criterion_id": "repair:wrong-result",
        "revision": "a" * 40,
        "effort": EFFORT,
        "method": "check",
        "signed_by": "t",
        "result": "fail",
    }
    return project.create(
        record_type="tuner:check-run", subject="repair:wrong-result", payload=payload
    )["id"]


def _refused(tmp_path: Path, fields: dict[str, str], config: str) -> str:
    project, repo = make_world(tmp_path, config=config)
    _repair(project, **fields)
    _link(project)
    with pytest.raises(preflight.Refused) as refused:
        preflight.prepare(project, repo, PHASE)
    assert git(repo, "branch", "--list", "phase/ph") == ""
    assert not (repo / ".worktrees").exists()
    return str(refused.value)


@pytest.mark.parametrize(
    ("fields", "config", "missing"),
    [
        ({}, META, ["a repro or an approved exception", "a regression_test"]),
        ({**EXCEPTION}, META, ["a regression_test"]),
        (
            {**EXCEPTION, "regression_test": TEST},
            '\n[verify.meta]\nrunner = ["true", "{tests}", "--out={report}"]\n',
            ["a pytest runner"],
        ),
        ({"proof": "visual"}, META, ["a repro or an approved exception"]),
        (
            {**EXCEPTION, "regression_test": TEST},
            '\n[verify.meta]\nrunner = ["python", "-m", "pytest", "{tests}"]\n',
            ["{report}"],
        ),
    ],
)
def test_a_start_names_each_repair_and_what_is_missing(
    tmp_path: Path, fields: dict[str, str], config: str, missing: list[str]
) -> None:
    message = _refused(tmp_path, fields, config)

    assert "repair wrong-result needs" in message
    for item in missing:
        assert item in message


def test_a_start_with_a_repro_and_a_test_proceeds(tmp_path: Path) -> None:
    project, repo = make_world(tmp_path, config=META)
    _repair(project, repro=_failed_run(project), regression_test=TEST)
    _link(project)

    ready = preflight.prepare(project, repo, PHASE)

    assert ready.place.worktree.is_dir()


def test_a_start_with_an_approved_exception_and_another_proof_method_proceeds(
    tmp_path: Path,
) -> None:
    project, repo = make_world(tmp_path)
    _repair(project, proof="visual", **EXCEPTION)
    _link(project)

    assert preflight.prepare(project, repo, PHASE).place.worktree.is_dir()


def test_a_start_needs_one_start_check_for_every_linked_repair(tmp_path: Path) -> None:
    project, repo = make_world(tmp_path, config=META)
    _repair(project, repro=_failed_run(project), regression_test=TEST)
    open_repair(
        project,
        "second",
        title="Second",
        source="manual",
        observed="o",
        expected="e",
        fields={"effort": EFFORT},
    )
    phase = project.resolve("score:phase", PHASE)
    project.update(phase["id"], payload={"repairs": ["wrong-result", "second"]})

    with pytest.raises(preflight.Refused) as refused:
        preflight.prepare(project, repo, PHASE)

    assert "repair second needs" in str(refused.value)
    assert "wrong-result needs" not in str(refused.value)


def _proving_world(tmp_path: Path) -> tuple[Project, Path]:
    project, repo = make_world(tmp_path, config=PHASE_CHECKS + META)
    (repo / "app.py").write_text(BUG, encoding="utf-8")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_existing.py").write_text("def test_existing():\n    pass\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "buggy product")
    _repair(project, regression_test=TEST, **EXCEPTION)
    _link(project)
    return project, repo


def _fixing(test_on_build: str, test_on_repair: str) -> Callable[[Call], str | None]:
    def behave(call: Call) -> str | None:
        if call.role == "review":
            return REVIEW_PASS
        (call.cwd / "tests").mkdir(exist_ok=True)
        if call.role == "repair":
            (call.cwd / "tests" / "test_app.py").write_text(test_on_repair)
            return None
        write_tasks(call)
        (call.cwd / "app.py").write_text(FIX)
        (call.cwd / "tests" / "test_app.py").write_text(test_on_build)
        return None

    return behave


def test_a_proof_that_fails_enters_the_fix_round_and_blocks_the_gate_until_it_passes(
    tmp_path: Path,
) -> None:
    project, repo = _proving_world(tmp_path)
    runner = FakeRunner(_fixing(WEAK_TEST, GOOD_TEST))
    run = start_run(project, repo, runner)
    assert build(run) is None
    tree = run.ready.place.worktree

    assert verify(run) is None

    assert runner.roles() == ["build", "repair", "review"]
    prompt = runner.calls[1].prompt
    for expected in ("wrong-result", TEST, "passes-on-base", "Base ", "Head "):
        assert expected in prompt
    assert "## Output of check:ph:repair-wrong-result" in prompt
    assert "commit: " in prompt and "outcome: passed" in prompt
    first, second = proof_runs(project.records(), PHASE, "wrong-result")
    assert (first.passed, first.reason) == (False, "passes-on-base")
    assert (second.passed, second.reason) == (True, None)
    assert (first.base_outcome, first.head_outcome) == ("passed", "passed")
    assert (second.base_outcome, second.head_outcome) == ("failed", "passed")
    assert gate.missing_terms(gate.gate_terms(project, PHASE, head_worktree=tree)) == []
    names = [term.name for term in gate.gate_terms(project, PHASE, head_worktree=tree)]
    assert "repair-proof:wrong-result" in names


def test_a_proof_that_never_passes_keeps_the_gate_closed(tmp_path: Path) -> None:
    project, repo = _proving_world(tmp_path)
    runner = FakeRunner(_fixing(WEAK_TEST, WEAK_TEST + "\n# touched\n"))
    run = start_run(project, repo, runner)
    assert build(run) is None
    tree = run.ready.place.worktree

    blocker = verify(run)

    assert blocker is not None
    assert "review" not in runner.roles()
    missing = gate.missing_terms(gate.gate_terms(project, PHASE, head_worktree=tree))
    proof = [term for term in missing if term.name == "repair-proof:wrong-result"]
    assert proof and "passes-on-base" in proof[0].detail


def test_a_recorded_proof_at_the_head_is_not_run_again(tmp_path: Path) -> None:
    project, repo = _proving_world(tmp_path)
    runner = FakeRunner(_fixing(GOOD_TEST, GOOD_TEST))
    run = start_run(project, repo, runner)
    assert build(run) is None

    assert verify(run) is None
    assert verify(run) is None

    assert len(proof_runs(project.records(), PHASE, "wrong-result")) == 1


def test_a_visual_repair_does_not_enter_the_gate(tmp_path: Path) -> None:
    project, repo = make_world(tmp_path, config=PHASE_CHECKS)
    _repair(project, proof="visual", **EXCEPTION)
    _link(project)
    runner = FakeRunner(_fixing(GOOD_TEST, GOOD_TEST))
    run = start_run(project, repo, runner)
    assert build(run) is None

    assert verify(run) is None

    names = [
        term.name
        for term in gate.gate_terms(project, PHASE, head_worktree=run.ready.place.worktree)
    ]
    assert not any(name.startswith("repair-proof") for name in names)
    assert proof_runs(project.records(), PHASE) == []


def _merge_world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Project, Path, Pull]:
    project, repo, pull = repository(tmp_path, CONFIG)
    _repair(project, proof="visual", **EXCEPTION)
    _link(project)
    evidence_source(monkeypatch, pull, lambda head: evidence(head, "pass"))
    monkeypatch.setattr(job, "github_client", lambda root: pull)
    monkeypatch.setattr(
        "orchestra.stage.deliver.merge_loop.ingest_results", lambda *args: Ingested([], [])
    )
    return project, repo, pull


def test_a_repair_without_a_sign_off_blocks_the_merge_until_a_person_signs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo, pull = _merge_world(tmp_path, monkeypatch)

    delivered = drive(repo, pull, FakeRunner(behave))

    assert not delivered.blocked
    assert not pull.draft
    assert pull.squashes == []
    (decision,) = project.list("conductor:merge-decision")
    assert decision["payload"]["decision"] == "blocked"
    reasons = json.dumps(decision["payload"]["reasons"])
    assert "repair-sign-off" in reasons and "wrong-result" in reasons
    state = read_run_state(repo, PHASE)
    assert state is not None and state.status == "done"
    with pytest.raises(job.MergeRequestError, match="wrong-result"):
        job.change_merge_request(project, repo, PHASE, pull.head)

    sign_off(project, "wrong-result", phase=PHASE, revision=pull.head, signed_by="Pat")
    job.change_merge_request(project, repo, PHASE, pull.head)
    merged = drive(repo, pull, FakeRunner(behave))

    assert not merged.blocked
    assert pull.squashes == [pull.head]
    record = project.find("score:repair", "wrong-result")
    assert record is not None
    repair = read_repair(record)
    assert (repair.resolution, repair.merge_commit) == ("fixed", pull.merge_commit_sha(7))
    assert Workspace.resolve(repo).open().validate() == []


def test_a_sign_off_of_another_head_does_not_unblock_the_merge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo, pull = _merge_world(tmp_path, monkeypatch)
    drive(repo, pull, FakeRunner(behave))
    sign_off(project, "wrong-result", phase=PHASE, revision="e" * 40, signed_by="Pat")

    with pytest.raises(job.MergeRequestError, match="wrong-result"):
        job.change_merge_request(project, repo, PHASE, pull.head)
