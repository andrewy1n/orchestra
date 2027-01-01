from __future__ import annotations

import io
import json
from collections.abc import Callable
from pathlib import Path

import pytest
from deliver_run_support import PHASE_CHECKS, REVIEW_PASS, Call, FakeClock, FakeRunner, write_tasks
from deliver_support import PHASE, git, make_world

from orchestra.canon.project import Project
from orchestra.canon.workspace import Workspace, data_dir
from orchestra.conductor.landing.merge_evidence import (
    CheckEvidence,
    CheckState,
    EvidenceSnapshot,
    RequiredCheck,
)
from orchestra.config.project_config import ProjectConfig
from orchestra.stage.deliver import Delivered, deliver
from orchestra.tools.github import GitHubCheck, GitHubPullRequestDetails, GitHubRun
from orchestra.tuner.selection.coverage_map import MAP_FILENAME
from orchestra.views.cli import architecture_context, render_brief

URL = "https://github.com/o/r/pull/7"
CHECK = RequiredCheck("clean")
CONFIG = (
    PHASE_CHECKS.replace("poll_interval_s = 1", "poll_interval_s = 1\njob_timeout_s = 10")
    + """
[land]
adapter = "github-pr"
merge = "human"

[merge_evidence]
adapter = "github-actions"

[ci.workflows]
post-merge = ".github/workflows/post-merge.yml"
"""
)


class Pull:
    def __init__(self, repo: Path) -> None:
        self.repo = repo
        self.head = ""
        self.opened = False
        self.draft = False
        self.body = ""
        self.merged = False
        self.reruns: list[int] = []
        self.squashes: list[str] = []
        self.conflicting = False
        self.conclusion = "success"
        self.base_branch = "main"
        self.remote: Path | None = None

    def base_tip(self) -> str:
        return git(self.remote or self.repo, "rev-parse", self.base_branch)

    def push_branch(self, remote: str, branch: str) -> None:
        self.head = git(self.repo, "rev-parse", branch)
        if self.remote is not None:
            git(self.repo, "push", "-q", "--force", "origin", branch)

    def find_pull_request(self, head: str) -> tuple[int, str] | None:
        return (7, URL) if self.opened else None

    def create_pull_request(
        self, head: str, base: str, title: str, body: str, *, draft: bool = False
    ) -> tuple[int, str]:
        self.opened = True
        self.draft = draft
        self.body = body
        return 7, URL

    def update_pull_request(self, number: int, title: str, body: str) -> None:
        self.body = body

    def pull_request_body(self, number: int) -> str:
        return self.body

    def pull_request_is_draft(self, number: int) -> bool:
        return self.draft

    def set_pull_request_draft(self, number: int, *, draft: bool) -> None:
        self.draft = draft

    def head_sha(self, number: int) -> str:
        return self.head

    def checks(self, number: int) -> tuple[GitHubCheck, ...]:
        raise AssertionError("use the required-check evidence adapter")

    def pull_request_details(self, number: int) -> GitHubPullRequestDetails:
        base = self.base_tip()
        conflicts = self.conflicting and git(self.repo, "merge-base", self.head, base) != base
        return GitHubPullRequestDetails(
            number,
            URL,
            "MERGED" if self.merged else "OPEN",
            self.draft,
            self.head,
            self.base_branch,
            base,
            "CONFLICTING" if conflicts else "MERGEABLE",
        )

    def pull_request_state(self, number: int) -> tuple[str, str]:
        return self.pull_request_details(number).state, self.head

    def rerun_failed_jobs(self, run_number: int) -> None:
        self.reruns.append(run_number)

    def failed_check_log(self, job_number: int) -> str:
        return "a" * 7000 + "CI failure detail"

    def squash_merge(self, number: int, expected_head: str) -> None:
        assert expected_head == self.head
        self.squashes.append(expected_head)
        self.merged = True
        if self.remote is not None:
            tree = git(self.remote, "rev-parse", f"{expected_head}^{{tree}}")
            squash = git(
                self.remote,
                "-c",
                "user.name=GitHub",
                "-c",
                "user.email=noreply@example.com",
                "commit-tree",
                tree,
                "-p",
                self.base_tip(),
                "-m",
                f"squash {expected_head}",
            )
            git(self.remote, "update-ref", f"refs/heads/{self.base_branch}", squash)

    def merge_commit_sha(self, number: int) -> str:
        return self.base_tip()

    def workflow_runs(self, workflow: str, commit: str) -> tuple[GitHubRun, ...]:
        assert workflow == "post-merge.yml"
        assert commit == self.merge_commit_sha(7)
        return (GitHubRun(42, "completed", self.conclusion),)


def behave(call: Call) -> str | None:
    if call.role == "review":
        return REVIEW_PASS
    if call.role == "outcome":
        return """## Outcome

### Landed

- a

### Deviations

- none

### Provides

- none

### Deferred

- none

### Met exit criteria

- none
"""
    if call.role == "repair":
        assert "CI failure detail" in call.prompt
        (call.cwd / "a.txt").write_text("repaired\n")
    else:
        write_tasks(call)
    return None


def repository(tmp_path: Path, config: str = CONFIG) -> tuple[Project, Path, Pull]:
    project, repo = make_world(tmp_path, config=config)
    git(repo, "remote", "add", "origin", ".")
    return project, repo, Pull(repo)


MILESTONE = "milestone/launch"
MILESTONE_CONFIG = CONFIG.replace('merge = "human"', 'merge = "human"\nmilestone = "auto"')


def milestone_repository(
    tmp_path: Path, config: str = MILESTONE_CONFIG, *, local: bool = False
) -> tuple[Project, Path, Pull]:
    project, repo = make_world(tmp_path, config=config)
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", str(origin))
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "push", "-q", "origin", "main", f"main:refs/heads/{MILESTONE}")
    if local:
        git(repo, "branch", MILESTONE, "main")
    phase = project.resolve("score:phase", PHASE)
    project.update(
        phase["id"], body=(phase.get("body") or "").replace("base: main", f"base: {MILESTONE}")
    )
    pull = Pull(repo)
    pull.remote = origin
    pull.base_branch = MILESTONE
    return project, repo, pull


def evidence(head: str, state: CheckState, job: int = 2) -> EvidenceSnapshot:
    result = CheckEvidence(CHECK, state, head, f"https://github.com/o/r/actions/runs/1/job/{job}")
    return EvidenceSnapshot(head, (CHECK,), (result,))


def evidence_source(
    monkeypatch: pytest.MonkeyPatch, pull: Pull, read: Callable[[str], EvidenceSnapshot]
) -> None:
    def collect(root: Path, url: str, config: ProjectConfig) -> EvidenceSnapshot:
        assert url == URL
        return read(pull.head)

    monkeypatch.setattr("orchestra.stage.deliver.merge_loop.collect_evidence", collect)


def drive(
    repo: Path,
    pull: Pull,
    runner: FakeRunner,
    clock: FakeClock | None = None,
    *,
    phase: str = PHASE,
) -> Delivered:
    clock = clock or FakeClock()
    return deliver(
        Workspace.resolve(repo),
        repo,
        phase,
        stream=io.StringIO(),
        render_brief=render_brief,
        architecture_context=architecture_context,
        adapter_for=lambda spec: runner,
        client_for=lambda root: pull,
        clock=clock.time,
        sleep=clock.sleep,
        cwd=repo,
    )


@pytest.mark.parametrize("mode", ["pass", "rerun", "repair", "timeout", "missing", "foreign"])
def test_ready_delivery_follows_required_ci(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    project, repo, pull = repository(tmp_path)
    original = ""

    def read(head: str) -> EvidenceSnapshot:
        nonlocal original
        original = original or head
        if mode == "foreign":
            pull.head = "f" * 40
            return evidence(pull.head, "pass")
        if mode == "timeout":
            return evidence(head, "pending")
        if mode == "missing":
            return evidence(head, "missing")
        if head != original or mode == "pass" or (mode == "rerun" and pull.reruns):
            return evidence(head, "pass", 3)
        return evidence(head, "fail", 3 if pull.reruns else 2)

    evidence_source(monkeypatch, pull, read)
    runner = FakeRunner(behave)
    delivered = drive(repo, pull, runner)
    if mode in ("timeout", "missing", "foreign"):
        assert delivered.blocked
        assert {"timeout": "timed out", "missing": "missing", "foreign": "expected"}[
            mode
        ] in delivered.blocker
    else:
        assert not delivered.blocked
        assert (
            project.list("conductor:merge-decision")[0]["payload"]["decision"] == "wait-for-human"
        )
    assert pull.reruns == ([1] if mode in ("rerun", "repair") else [])
    assert runner.roles().count("repair") == (1 if mode == "repair" else 0)
    if mode == "repair":
        assert pull.head != original
        assert "repaired" in git(repo, "show", f"{pull.head}:a.txt")


CI_MODE_CONFIG = (
    CONFIG.replace("[ci.workflows]\n", '[ci.workflows]\nschedule = "scheduled.yml"\n')
    + """
[verification]
full_suite = "ci"

[verify.test-impacted]
base = "main"
max_map_age_days = 14
full_suite = ["clean"]

[checks.test-impacted]
kind = "static"
command = "true"

[ci]
checks = ["clean"]
"""
)


class LoggedPull(Pull):
    def failed_check_log(self, job_number: int) -> str:
        prefix = "suite\tRun tests\t2026-01-01T00:00:00.000Z "
        return (
            f"{prefix}CI failure detail\n"
            f"{prefix}\x1b[31mFAILED\x1b[0m tests/test_a.py::test_one - assert 0\n"
            f"{prefix}FAILED tests/test_b.py::test_two - assert 0\n"
        )


@pytest.mark.parametrize("mode", ["fails once", "fails twice", "repair changes nothing"])
def test_a_suite_failure_in_ci_mode_gets_one_rerun_and_then_one_repair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    project, repo, _unused = repository(tmp_path, CI_MODE_CONFIG)
    fresh_map = {
        "schema_version": 1,
        "commit": git(repo, "rev-parse", "main"),
        "entries": {"a.py": ["test_a.py"]},
    }
    (data_dir(project) / MAP_FILENAME).write_text(json.dumps(fresh_map))
    pull = LoggedPull(repo)
    original = ""
    briefs: list[str] = []

    def read(head: str) -> EvidenceSnapshot:
        nonlocal original
        original = original or head
        if head != original or (mode == "fails once" and pull.reruns):
            return evidence(head, "pass", 4)
        return evidence(head, "fail", 3 if pull.reruns else 2)

    def fix(call: Call) -> str | None:
        if call.role != "repair":
            return behave(call)
        briefs.append(call.prompt)
        if mode == "fails twice":
            (call.cwd / "a.txt").write_text("repaired\n")
        return None

    evidence_source(monkeypatch, pull, read)
    runner = FakeRunner(fix)

    delivered = drive(repo, pull, runner)

    assert pull.reruns == [1]
    assert runner.roles().count("repair") == (0 if mode == "fails once" else 1)
    for brief in briefs:
        assert "- tests/test_a.py::test_one\n- tests/test_b.py::test_two" in brief
        assert "Run these tests first. Change no code when they pass." in brief
    if mode != "repair changes nothing":
        assert not delivered.blocked, delivered.blocker
        return
    assert "the repair made no changes: clean" in delivered.blocker
    assert pull.head == original

    again = drive(repo, pull, runner)

    assert "the repair made no changes: clean" in again.blocker
    assert pull.reruns == [1]
    assert runner.roles().count("repair") == 1
    assert pull.head == original
