from __future__ import annotations

import io
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import pytest
from deliver_run_support import Call, FakeClock, FakeRunner
from deliver_support import git, make_world

from orchestra.conductor.landing.merge_evidence import (
    CheckEvidence,
    CheckState,
    EvidenceSnapshot,
    RequiredCheck,
)
from orchestra.config.project_config import ProjectConfig
from orchestra.stage.deliver.routing import NO_FLAGS
from orchestra.stage.deliver.sync import SyncResult, sync_main
from orchestra.tools.git import Git
from orchestra.tools.github import GitHubCheck, GitHubPullRequest, GitHubPullRequestDetails

SLUG = "launch"
MILESTONE = f"milestone/{SLUG}"
CHECK = RequiredCheck("clean")
CONFIG = """
[deliver]
poll_interval_s = 1
job_timeout_s = 10

[land]
adapter = "github-pr"

[merge_evidence]
adapter = "github-actions"
"""


class SyncPull:
    def __init__(self, repo: Path, origin: Path) -> None:
        self.repo = repo
        self.origin = origin
        self.pulls: list[GitHubPullRequest] = []
        self.pushes: list[str] = []
        self.merges: list[tuple[int, str]] = []
        self.created = 0

    def _tip(self, branch: str) -> str:
        return git(self.origin, "rev-parse", branch)

    def _head_sha(self, branch: str) -> str:
        found = Git(self.origin).branch_tip(branch)
        if found is None:
            found = Git(self.repo).branch_tip(branch)
        assert found is not None
        return found

    def push_branch(self, remote: str, branch: str) -> None:
        assert remote == "origin"
        self.pushes.append(branch)
        git(self.repo, "push", "-q", "origin", f"{branch}:{branch}")

    def find_pull_request(self, head: str) -> tuple[int, str] | None:
        for pull in self.pulls:
            if pull.head_branch == head and pull.state == "OPEN":
                return pull.number, pull.url
        return None

    def list_pull_requests(self) -> tuple[GitHubPullRequest, ...]:
        return tuple(reversed(self.pulls))

    def create_pull_request(
        self, head: str, base: str, title: str, body: str, *, draft: bool = False
    ) -> tuple[int, str]:
        assert base == MILESTONE
        assert not draft
        self.created += 1
        number = len(self.pulls) + 1
        url = f"https://github.com/o/r/pull/{number}"
        self.pulls.append(
            GitHubPullRequest(
                number,
                url,
                "OPEN",
                False,
                None,
                head,
                self._head_sha(head),
                title,
                1,
                0,
            )
        )
        return number, url

    def pull_request_details(self, number: int) -> GitHubPullRequestDetails:
        pull = next(item for item in self.pulls if item.number == number)
        return GitHubPullRequestDetails(
            pull.number,
            pull.url,
            pull.state,
            pull.is_draft,
            pull.head_sha,
            MILESTONE,
            self._tip(MILESTONE),
            "MERGEABLE",
        )

    def merge_commit(self, number: int, expected_head: str) -> None:
        pull = next(item for item in self.pulls if item.number == number)
        assert expected_head == pull.head_sha
        self.merges.append((number, expected_head))
        tree = git(self.origin, "rev-parse", f"{expected_head}^{{tree}}")
        merged = git(
            self.origin,
            "-c",
            "user.name=GitHub",
            "-c",
            "user.email=noreply@example.com",
            "commit-tree",
            tree,
            "-p",
            self._tip(MILESTONE),
            "-p",
            expected_head,
            "-m",
            f"Merge pull request #{number}",
        )
        git(self.origin, "update-ref", f"refs/heads/{MILESTONE}", merged)
        self.pulls[number - 1] = GitHubPullRequest(
            pull.number,
            pull.url,
            "MERGED",
            False,
            datetime.now(UTC),
            pull.head_branch,
            pull.head_sha,
            pull.title,
            pull.additions,
            pull.deletions,
        )

    def merge_commit_sha(self, number: int) -> str:
        return self._tip(MILESTONE)

    def update_pull_request(self, number: int, title: str, body: str) -> None:
        raise AssertionError("sync does not update the pull request")

    def pull_request_is_draft(self, number: int) -> bool:
        return False

    def set_pull_request_draft(self, number: int, *, draft: bool) -> None:
        raise AssertionError("sync does not change draft state")

    def head_sha(self, number: int) -> str:
        return next(item.head_sha for item in self.pulls if item.number == number)

    def checks(self, number: int) -> tuple[GitHubCheck, ...]:
        raise AssertionError("use the required-check evidence adapter")

    def seed(
        self,
        head: str,
        state: Literal["OPEN", "CLOSED", "MERGED"],
        *,
        head_sha: str | None = None,
    ) -> GitHubPullRequest:
        number = len(self.pulls) + 1
        url = f"https://github.com/o/r/pull/{number}"
        pull = GitHubPullRequest(
            number,
            url,
            state,
            False,
            datetime.now(UTC) if state == "MERGED" else None,
            head,
            head_sha or self._head_sha(head),
            "seeded",
            1,
            0,
        )
        self.pulls.append(pull)
        return pull


def evidence(head: str, state: CheckState) -> EvidenceSnapshot:
    result = CheckEvidence(CHECK, state, head, "https://github.com/o/r/actions/runs/1/job/2")
    return EvidenceSnapshot(head, (CHECK,), (result,))


def evidence_source(
    monkeypatch: pytest.MonkeyPatch,
    pull: SyncPull,
    read: Callable[[str], EvidenceSnapshot],
) -> None:
    def collect(root: Path, url: str, config: ProjectConfig) -> EvidenceSnapshot:
        assert url.startswith("https://github.com/o/r/pull/")
        head = pull.pulls[-1].head_sha
        return read(head)

    monkeypatch.setattr("orchestra.stage.deliver.sync.collect_evidence", collect)


def commit_file(repo: Path, name: str, text: str, message: str) -> str:
    (repo / name).write_text(text)
    git(repo, "add", name)
    git(repo, "commit", "-qm", message)
    return git(repo, "rev-parse", "HEAD")


def world(tmp_path: Path) -> tuple[Path, Path, SyncPull]:
    _, repo = make_world(tmp_path, config=CONFIG)
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", str(origin))
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "push", "-q", "origin", "main", f"main:refs/heads/{MILESTONE}")
    git(repo, "branch", MILESTONE, "main")
    return repo, origin, SyncPull(repo, origin)


def diverge(repo: Path, *, conflict: bool = False) -> tuple[str, str]:
    git(repo, "checkout", "-q", MILESTONE)
    milestone = commit_file(
        repo, "base.txt" if conflict else "milestone.txt", "from milestone\n", "milestone work"
    )
    git(repo, "push", "-q", "origin", MILESTONE)
    git(repo, "checkout", "-q", "main")
    main = commit_file(repo, "base.txt" if conflict else "main.txt", "from main\n", "main work")
    git(repo, "push", "-q", "origin", "main")
    return milestone, main


def drive(
    repo: Path,
    pull: SyncPull,
    runner: FakeRunner | None = None,
    clock: FakeClock | None = None,
) -> SyncResult:
    clock = clock or FakeClock()
    runner = runner or FakeRunner()
    return sync_main(
        repo,
        SLUG,
        flags=NO_FLAGS,
        stream=io.StringIO(),
        client_for=lambda root: pull,
        adapter_for=lambda spec: runner,
        clock=clock.time,
        sleep=clock.sleep,
    )


def sync_tree(repo: Path) -> Path:
    return Git(repo).common_dir() / "orchestra" / "milestone" / SLUG / "sync" / "tree"


def assert_cleaned(repo: Path, origin: Path, main_tip: str) -> None:
    assert not sync_tree(repo).exists()
    assert Git(repo).branch_tip(f"sync/{SLUG}-{main_tip[:12]}") is None
    assert Git(repo).branch_tip(MILESTONE) == git(origin, "rev-parse", MILESTONE)


def test_a_clean_sync_lands_a_two_parent_merge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, origin, pull = world(tmp_path)
    evidence_source(monkeypatch, pull, lambda head: evidence(head, "pass"))
    milestone_tip, main_tip = diverge(repo)
    result = drive(repo, pull)
    landed = git(origin, "rev-parse", MILESTONE)
    parents = git(origin, "rev-parse", f"{landed}^1", f"{landed}^2").splitlines()
    sync_head = parents[1]
    assert result.state == "merged"
    assert result.url == pull.pulls[0].url
    assert parents[0] == milestone_tip
    assert git(origin, "rev-parse", f"{sync_head}^1") == milestone_tip
    assert git(origin, "rev-parse", f"{sync_head}^2") == main_tip
    assert Git(origin).is_ancestor(main_tip, landed)
    assert pull.created == 1
    assert pull.merges == [(1, sync_head)]
    assert_cleaned(repo, origin, main_tip)


def test_an_already_current_branch_changes_nothing(tmp_path: Path) -> None:
    repo, origin, pull = world(tmp_path)
    before_local = git(repo, "rev-parse", MILESTONE)
    before_origin = git(origin, "rev-parse", MILESTONE)
    before_main = git(origin, "rev-parse", "main")
    result = drive(repo, pull)
    assert result == SyncResult("current")
    assert git(repo, "rev-parse", MILESTONE) == before_local
    assert git(origin, "rev-parse", MILESTONE) == before_origin
    assert git(origin, "rev-parse", "main") == before_main
    assert pull.pushes == []
    assert pull.created == 0
    assert not sync_tree(repo).exists()


def test_a_repaired_conflict_lands_the_resolved_merge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, origin, pull = world(tmp_path)
    evidence_source(monkeypatch, pull, lambda head: evidence(head, "pass"))
    _, main_tip = diverge(repo, conflict=True)

    def resolve(call: Call) -> str | None:
        assert call.role == "resolve"
        assert "main" in call.prompt
        (call.cwd / "base.txt").write_text("from milestone\nfrom main\n")
        return None

    runner = FakeRunner(resolve)
    result = drive(repo, pull, runner)
    landed = git(origin, "rev-parse", MILESTONE)
    assert result.state == "merged"
    assert runner.roles() == ["resolve"]
    assert git(origin, "show", f"{landed}:base.txt") == "from milestone\nfrom main"
    assert Git(origin).is_ancestor(main_tip, landed)
    assert_cleaned(repo, origin, main_tip)


def test_an_unresolved_conflict_stops_and_leaves_the_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, origin, pull = world(tmp_path)
    evidence_source(monkeypatch, pull, lambda head: evidence(head, "pass"))
    milestone_tip, main_tip = diverge(repo, conflict=True)

    def refuse(call: Call) -> str | None:
        assert call.role == "resolve"
        return "BLOCKED main: contract-repo: cannot reconcile the changes"

    result = drive(repo, pull, FakeRunner(refuse))
    assert result.state == "stopped"
    assert result.reason == "sync-conflict"
    assert git(repo, "rev-parse", MILESTONE) == milestone_tip
    assert git(origin, "rev-parse", MILESTONE) == milestone_tip
    assert git(origin, "rev-parse", "main") == main_tip
    assert pull.created == 0
    assert_cleaned(repo, origin, main_tip)


def test_a_failed_check_stops_without_merging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, origin, pull = world(tmp_path)
    evidence_source(monkeypatch, pull, lambda head: evidence(head, "fail"))
    milestone_tip, main_tip = diverge(repo)
    result = drive(repo, pull)
    assert result.state == "stopped"
    assert result.reason == "sync-failed"
    assert "clean" in result.detail
    assert pull.merges == []
    assert git(origin, "rev-parse", MILESTONE) == milestone_tip
    assert git(origin, "rev-parse", "main") == main_tip
    assert_cleaned(repo, origin, main_tip)


def test_a_stale_base_stops_without_merging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, origin, pull = world(tmp_path)
    milestone_tip, main_tip = diverge(repo)

    def move_base(head: str) -> EvidenceSnapshot:
        tree = git(origin, "rev-parse", f"{MILESTONE}^{{tree}}")
        moved = git(
            origin,
            "-c",
            "user.name=GitHub",
            "-c",
            "user.email=noreply@example.com",
            "commit-tree",
            tree,
            "-p",
            milestone_tip,
            "-m",
            "milestone moved",
        )
        git(origin, "update-ref", f"refs/heads/{MILESTONE}", moved)
        return evidence(head, "pass")

    evidence_source(monkeypatch, pull, move_base)
    result = drive(repo, pull)
    assert result.state == "stopped"
    assert result.reason == "sync-stale"
    assert pull.merges == []
    assert git(origin, "rev-parse", "main") == main_tip
    assert git(repo, "rev-parse", MILESTONE) == milestone_tip
    assert not sync_tree(repo).exists()
    assert Git(repo).branch_tip(f"sync/{SLUG}-{main_tip[:12]}") is None


def test_a_closed_unmerged_pull_request_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, origin, pull = world(tmp_path)
    evidence_source(monkeypatch, pull, lambda head: evidence(head, "pass"))
    milestone_tip, main_tip = diverge(repo)
    pull.seed(f"sync/{SLUG}-{main_tip[:12]}", "CLOSED", head_sha=main_tip)
    result = drive(repo, pull)
    assert result.state == "stopped"
    assert result.reason == "sync-failed"
    assert pull.created == 0
    assert pull.merges == []
    assert git(origin, "rev-parse", MILESTONE) == milestone_tip
    assert git(origin, "rev-parse", "main") == main_tip


def test_a_resume_after_a_repaired_conflict_reuses_the_pushed_branch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, origin, pull = world(tmp_path)
    evidence_source(monkeypatch, pull, lambda head: evidence(head, "pass"))
    _, main_tip = diverge(repo, conflict=True)

    def resolve(call: Call) -> str | None:
        (call.cwd / "base.txt").write_text("from milestone\nfrom main\n")
        return None

    runner = FakeRunner(resolve)
    original = pull.create_pull_request

    def stop_before_create(
        head: str, base: str, title: str, body: str, *, draft: bool = False
    ) -> tuple[int, str]:
        raise RuntimeError("cut after push")

    monkeypatch.setattr(pull, "create_pull_request", stop_before_create)
    with pytest.raises(RuntimeError, match="cut after push"):
        drive(repo, pull, runner)
    monkeypatch.setattr(pull, "create_pull_request", original)
    pushed = git(origin, "rev-parse", f"sync/{SLUG}-{main_tip[:12]}")
    result = drive(repo, pull, runner)
    landed = git(origin, "rev-parse", MILESTONE)
    assert result.state == "merged"
    assert runner.roles() == ["resolve"]
    assert len(pull.pushes) == 1
    assert pull.created == 1
    assert pull.merges == [(1, pushed)]
    assert Git(origin).is_ancestor(main_tip, landed)
    assert_cleaned(repo, origin, main_tip)


def test_a_pushed_branch_on_a_moved_milestone_stops_as_stale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo, origin, pull = world(tmp_path)
    evidence_source(monkeypatch, pull, lambda head: evidence(head, "pass"))
    milestone_tip, main_tip = diverge(repo)
    head = f"sync/{SLUG}-{main_tip[:12]}"
    git(repo, "checkout", "-q", "-b", head, "main")
    git(repo, "push", "-q", "origin", head)
    git(repo, "checkout", "-q", "main")
    git(repo, "branch", "-D", head)
    result = drive(repo, pull)
    assert result.state == "stopped"
    assert result.reason == "sync-stale"
    assert pull.created == 0
    assert git(origin, "rev-parse", MILESTONE) == milestone_tip


@pytest.mark.parametrize(
    ("cut", "fast_forward"),
    [("push", False), ("push", True), ("pull-request", False), ("merge", False)],
)
def test_a_resume_continues_after_a_cut(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cut: str, fast_forward: bool
) -> None:
    repo, origin, pull = world(tmp_path)
    evidence_source(monkeypatch, pull, lambda head: evidence(head, "pass"))
    if fast_forward:
        main_tip = commit_file(repo, "main.txt", "main\n", "Advance main")
        git(repo, "push", "-q", "origin", "main")
    else:
        _, main_tip = diverge(repo)
    if cut == "push":
        original = pull.create_pull_request

        def stop_before_create(
            head: str, base: str, title: str, body: str, *, draft: bool = False
        ) -> tuple[int, str]:
            raise RuntimeError("cut after push")

        monkeypatch.setattr(pull, "create_pull_request", stop_before_create)
        with pytest.raises(RuntimeError, match="cut after push"):
            drive(repo, pull)
        monkeypatch.setattr(pull, "create_pull_request", original)
        assert pull.pushes
        assert pull.created == 0
        if fast_forward:
            assert git(origin, "rev-parse", pull.pushes[0]) == main_tip
    elif cut == "pull-request":

        def stop_after_create(root: Path, url: str, config: ProjectConfig) -> EvidenceSnapshot:
            raise RuntimeError("cut after pull request")

        monkeypatch.setattr("orchestra.stage.deliver.sync.collect_evidence", stop_after_create)
        with pytest.raises(RuntimeError, match="cut after pull request"):
            drive(repo, pull)
        evidence_source(monkeypatch, pull, lambda head: evidence(head, "pass"))
        assert pull.created == 1
        assert pull.merges == []
    else:
        original_merge = pull.merge_commit

        def merge_then_cut(number: int, expected_head: str) -> None:
            original_merge(number, expected_head)
            raise RuntimeError("cut after merge")

        monkeypatch.setattr(pull, "merge_commit", merge_then_cut)
        with pytest.raises(RuntimeError, match="cut after merge"):
            drive(repo, pull)
        monkeypatch.setattr(pull, "merge_commit", original_merge)
        assert pull.merges

    result = drive(repo, pull)
    landed = git(origin, "rev-parse", MILESTONE)
    if cut == "merge":
        assert result.state == "current"
    else:
        assert result.state == "merged"
        assert pull.created == 1
        assert len(pull.merges) == 1
    assert Git(origin).is_ancestor(main_tip, landed)
    assert len(pull.pushes) == 1
    if fast_forward:
        assert git(origin, "rev-parse", f"{landed}^2") == main_tip
    assert_cleaned(repo, origin, main_tip)
