from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest
from deliver_run_support import FakeRunner
from deliver_support import PHASE, git

from orchestra.canon import record_payload
from orchestra.canon.project import Project
from orchestra.conductor.landing.merge_evidence import EvidenceSnapshot
from orchestra.conductor.landing.merge_request import write_merge_request
from orchestra.config.project_config import ProjectConfig
from orchestra.stage.deliver import log_directory
from orchestra.stage.ingest import Commit, Ingested
from orchestra.tools.github import GitHubError
from orchestra.tools.pinned_code import PIN_ENV
from tests.deliver.test_merge_loop_ci import (
    CONFIG,
    MILESTONE,
    Pull,
    behave,
    drive,
    evidence,
    evidence_source,
    milestone_repository,
    repository,
)


@pytest.fixture(autouse=True)
def pin_phase_verification_to_this_checkout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(PIN_ENV, str(Path(__file__).resolve().parents[2]))


@pytest.mark.parametrize("already_merged", [False, True])
def test_delivery_merges_exact_head_and_closes_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    already_merged: bool,
) -> None:
    config = CONFIG if already_merged else CONFIG.replace('merge = "human"', 'merge = "auto"')
    project, repo, pull = repository(tmp_path, config)
    evidence_source(monkeypatch, pull, lambda head: evidence(head, "pass"))
    commits: list[str] = []

    def ingest(project: Project, root: Path, source: Commit) -> Ingested:
        commits.append(source.sha)
        return Ingested([], [])

    monkeypatch.setattr("orchestra.stage.deliver.merge_loop.ingest_results", ingest)
    if already_merged:
        assert not drive(repo, pull, FakeRunner(behave)).blocked
        pull.merged = True
    assert not drive(repo, pull, FakeRunner(behave)).blocked
    assert pull.squashes == ([] if already_merged else [pull.head])
    assert project.resolve("score:phase", PHASE)["lifecycle_state"] == "done"
    assert not (repo / ".worktrees" / PHASE).exists()
    assert commits == [pull.merge_commit_sha(7)]
    assert not drive(repo, pull, FakeRunner(behave)).blocked
    assert commits == [pull.merge_commit_sha(7)]


def test_a_changed_head_at_squash_blocks_without_closing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo, pull = repository(tmp_path, CONFIG.replace('merge = "human"', 'merge = "auto"'))
    evidence_source(monkeypatch, pull, lambda head: evidence(head, "pass"))

    def refuse(number: int, expected_head: str) -> None:
        assert expected_head == pull.head
        pull.head = "f" * 40
        raise GitHubError("head changed before merge")

    monkeypatch.setattr(pull, "squash_merge", refuse)
    assert "head changed" in drive(repo, pull, FakeRunner(behave)).blocker
    assert project.resolve("score:phase", PHASE)["lifecycle_state"] == "in_progress"


def test_refused_close_resumes_without_another_merge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo, pull = repository(tmp_path, CONFIG.replace('merge = "human"', 'merge = "auto"'))
    evidence_source(monkeypatch, pull, lambda head: evidence(head, "pass"))
    monkeypatch.setattr(
        "orchestra.stage.deliver.merge_loop.ingest_results", lambda *args: Ingested([], [])
    )
    squash = pull.squash_merge
    dirty = repo / ".worktrees" / PHASE / "dirty.txt"

    def merge(number: int, expected_head: str) -> None:
        squash(number, expected_head)
        dirty.write_text("uncommitted\n")

    monkeypatch.setattr(pull, "squash_merge", merge)
    refused = drive(repo, pull, FakeRunner(behave))
    assert "MERGED" in refused.blocker and "uncommitted changes" in refused.blocker
    dirty.unlink()
    assert not drive(repo, pull, FakeRunner(behave)).blocked
    assert pull.squashes == [pull.head]
    assert project.resolve("score:phase", PHASE)["lifecycle_state"] == "done"


def add_next(project: Project) -> None:
    phase = project.resolve("score:phase", PHASE)
    blueprint = project.resolve("score:blueprint", PHASE)
    work = project.resolve("score:work-item", "a")
    project.create(
        record_type="score:phase",
        subject="next",
        payload={**record_payload(phase), "ordinal": 2},
        body=(phase.get("body") or "").replace("phase/ph", "phase/next"),
    )
    project.create(
        record_type="score:blueprint",
        subject="next",
        payload={**record_payload(blueprint), "phase": "next"},
        body=blueprint.get("body"),
    )
    project.create(
        record_type="score:work-item",
        subject="b",
        payload={**record_payload(work), "phase": "next", "title": "b"},
        body=work.get("body"),
    )


def test_failed_post_merge_workflow_stops_the_next_automatic_merge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo, first = repository(tmp_path, CONFIG.replace('merge = "human"', 'merge = "auto"'))
    add_next(project)
    first.conclusion = "failure"
    evidence_source(monkeypatch, first, lambda head: evidence(head, "pass"))
    monkeypatch.setattr(
        "orchestra.stage.deliver.merge_loop.ingest_results", lambda *args: Ingested([], [])
    )
    assert not drive(repo, first, FakeRunner(behave)).blocked
    assert project.list("tuner:finding")[0]["payload"]["needs"] == "human"

    second = Pull(repo)
    evidence_source(monkeypatch, second, lambda head: evidence(head, "pass"))
    delivered = drive(repo, second, FakeRunner(behave), phase="next")
    assert delivered.blocked
    assert not second.squashes
    assert git(repo, "rev-parse", "phase/next") == second.head


def test_a_milestone_phase_merges_closes_and_the_next_phase_starts_from_its_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo, first = milestone_repository(tmp_path)
    add_next(project)
    assert first.remote is not None
    origin = first.remote
    main_before = (git(repo, "rev-parse", "main"), git(origin, "rev-parse", "main"))
    monkeypatch.setattr(
        "orchestra.stage.deliver.merge_loop.ingest_results", lambda *args: Ingested([], [])
    )
    evidence_source(monkeypatch, first, lambda head: evidence(head, "pass"))

    assert not drive(repo, first, FakeRunner(behave)).blocked
    merged = git(origin, "rev-parse", MILESTONE)
    assert first.squashes == [first.head]
    assert merged != main_before[1]
    assert project.resolve("score:phase", PHASE)["lifecycle_state"] == "done"
    assert git(repo, "rev-parse", MILESTONE) == merged

    second = Pull(repo)
    second.remote = origin
    second.base_branch = MILESTONE
    evidence_source(monkeypatch, second, lambda head: evidence(head, "pass"))
    assert not drive(repo, second, FakeRunner(behave), phase="next").blocked
    git(repo, "merge-base", "--is-ancestor", merged, second.head)
    assert second.squashes == [second.head]
    assert project.resolve("score:phase", "next")["lifecycle_state"] == "done"
    assert git(repo, "rev-parse", MILESTONE) == git(origin, "rev-parse", MILESTONE) != merged
    assert (git(repo, "rev-parse", "main"), git(origin, "rev-parse", "main")) == main_before


def test_two_requested_phases_close_in_merge_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo, first = repository(tmp_path)
    add_next(project)
    second = Pull(repo)
    entered_ingestion = Event()
    second_read_ci = Event()
    release_ingestion = Event()
    closes: list[str] = []

    def read(root: Path, url: str, config: ProjectConfig) -> EvidenceSnapshot:
        if root.name == "next":
            if entered_ingestion.is_set():
                second_read_ci.set()
            return evidence(second.head, "pass")
        return evidence(first.head, "pass")

    def ingest(project: Project, root: Path, source: Commit) -> Ingested:
        if not entered_ingestion.is_set():
            assert project.resolve("score:phase", PHASE)["lifecycle_state"] == "done"
            assert project.resolve("score:phase", "next")["lifecycle_state"] == "in_progress"
            entered_ingestion.set()
            assert release_ingestion.wait(10)
            closes.append(PHASE)
        else:
            assert project.resolve("score:phase", "next")["lifecycle_state"] == "done"
            closes.append("next")
        return Ingested([], [])

    monkeypatch.setattr("orchestra.stage.deliver.merge_loop.collect_evidence", read)
    monkeypatch.setattr("orchestra.stage.deliver.merge_loop.ingest_results", ingest)
    assert not drive(repo, first, FakeRunner(behave)).blocked
    assert not drive(repo, second, FakeRunner(behave), phase="next").blocked
    write_merge_request(log_directory(repo, PHASE), first.head)
    write_merge_request(log_directory(repo, "next"), second.head)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first_result = pool.submit(drive, repo, first, FakeRunner(behave))
        try:
            assert entered_ingestion.wait(10)
            second_result = pool.submit(drive, repo, second, FakeRunner(behave), phase="next")
            assert second_read_ci.wait(10)
            assert not second.squashes
        finally:
            release_ingestion.set()
        assert first_result.result(timeout=10).result == "merged"
        assert second_result.result(timeout=10).result == "merged"
    assert closes == [PHASE, "next"]
