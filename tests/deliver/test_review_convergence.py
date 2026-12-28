from __future__ import annotations

from collections.abc import Callable, Iterable
from pathlib import Path
from typing import ParamSpec, TypeVar

import pytest
from deliver_run_support import (
    PHASE_CHECKS,
    REVIEW_PASS,
    Call,
    FakeRunner,
    needs_work,
    start_run,
    write_tasks,
)
from deliver_support import EFFORT, PHASE, make_world

from orchestra.canon.errors import StoreError
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, Record
from orchestra.composer.records import IDEA
from orchestra.conductor.verification.review.reviewer import parse_reviewer_output
from orchestra.score.planning.repair import REPAIR_TYPE
from orchestra.stage.deliver import verify_loop
from orchestra.stage.deliver.build_loop import build
from orchestra.stage.deliver.context import Run
from orchestra.tools import Git

P = ParamSpec("P")
T = TypeVar("T")


def _built(
    tmp_path: Path, second_review: str, *, delete_line: bool = False
) -> tuple[Project, Run, FakeRunner]:
    reviews = iter((needs_work(), second_review))

    def behave(call: Call) -> str | None:
        if call.role == "review":
            return next(reviews, REVIEW_PASS)
        if call.role == "repair":
            if delete_line:
                (call.cwd / "a.txt").write_text("a\n", encoding="utf-8")
            path = call.cwd / "repair.txt"
            content = path.read_text(encoding="utf-8") if path.exists() else ""
            path.write_text(content + "repaired\n", encoding="utf-8")
        else:
            write_tasks(call)
            if delete_line:
                (call.cwd / "a.txt").write_text("a\nremove me\n", encoding="utf-8")
        return None

    runner = FakeRunner(behave)
    project, repo = make_world(tmp_path, config=PHASE_CHECKS)
    run = start_run(project, repo, runner)
    assert build(run) is None
    return project, run, runner


def _late(location: str = "a.py:1") -> str:
    return needs_work().replace("R1", "R2").replace("a.py:1", location)


def _review_at_head(project: Project, run: Run) -> list[Record]:
    head = Git(run.ready.place.worktree).head()
    return [
        record
        for record in project.list("tuner:check-run")
        if record["payload"]["check"] == "review" and record["payload"]["revision"] == head
    ]


def test_a_late_finding_becomes_a_repair_and_review_passes(tmp_path: Path) -> None:
    project, run, runner = _built(tmp_path, _late())

    assert verify_loop.verify(run) is None

    assert runner.roles() == ["build", "review", "repair", "review"]
    (first_review,) = [
        record
        for record in project.list("tuner:check-run")
        if record["payload"]["check"] == "review" and record["payload"]["result"] == "fail"
    ]
    assert first_review.get("body") == needs_work()
    (review,) = _review_at_head(project, run)
    assert review["payload"]["result"] == "pass"
    parsed = parse_reviewer_output(review.get("body") or "")
    assert parsed["verdict"] == "PASS"
    (finding,) = parsed["findings"]
    assert finding.get("blocking") is False
    (follow_up,) = project.list("score:repair")
    assert follow_up["subject"] == finding.get("follow_up")
    assert follow_up["payload"] == {
        "title": finding["observed"],
        "effort": EFFORT,
        "source": f"review:{PHASE}",
    }
    assert "a is silent" in (follow_up.get("body") or "")


@pytest.mark.parametrize(("location", "delete_line"), [("repair.txt:1", False), ("a.txt:1", True)])
def test_a_finding_on_a_repair_line_starts_another_repair(
    tmp_path: Path, location: str, delete_line: bool
) -> None:
    project, run, runner = _built(tmp_path, _late(location), delete_line=delete_line)

    assert verify_loop.verify(run) is None

    assert runner.roles() == ["build", "review", "repair", "review", "repair", "review"]
    assert project.list(IDEA) == []


def test_an_unfixed_finding_still_blocks(tmp_path: Path) -> None:
    project, run, runner = _built(tmp_path, needs_work().replace("a is silent", "a remains silent"))

    assert "fixed none of its 1 failures" in (verify_loop.verify(run) or "")

    assert runner.roles() == ["build", "review", "repair", "review"]
    (review,) = _review_at_head(project, run)
    assert review["payload"]["result"] == "fail"
    assert project.list(IDEA) == []


def test_retry_reuses_the_written_repair(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project, run, _ = _built(tmp_path, _late())

    def stop_at_pass(record: Callable[P, T]) -> Callable[P, T]:
        def wrapped(*args: P.args, **kwargs: P.kwargs) -> T:
            if project.list(REPAIR_TYPE):
                raise RuntimeError("could not record the review")
            return record(*args, **kwargs)

        return wrapped

    with monkeypatch.context() as patch:
        patch.setattr(
            verify_loop, "record_input_check", stop_at_pass(verify_loop.record_input_check)
        )
        with pytest.raises(RuntimeError, match="could not record the review"):
            verify_loop.verify(run)

    (first,) = project.list(REPAIR_TYPE)
    assert _review_at_head(project, run) == []
    retry = start_run(project, run.ready.place.repo, FakeRunner(lambda call: _late()))
    assert verify_loop.verify(retry) is None
    assert project.list(REPAIR_TYPE) == [first]


def test_a_failed_repair_write_records_no_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, run, _ = _built(tmp_path, _late())

    apply_at_snapshot = Project.apply_at_snapshot

    def fail_repair(
        self: Project, operations: Iterable[JsonObject], token: str
    ) -> tuple[Record, ...]:
        ops = list(operations)
        if any(op.get("type") == REPAIR_TYPE for op in ops):
            raise StoreError("could not write repair")
        return apply_at_snapshot(self, ops, token)

    monkeypatch.setattr(Project, "apply_at_snapshot", fail_repair)
    with pytest.raises(StoreError, match="could not write repair"):
        verify_loop.verify(run)

    assert project.list(REPAIR_TYPE) == []
    assert _review_at_head(project, run) == []
