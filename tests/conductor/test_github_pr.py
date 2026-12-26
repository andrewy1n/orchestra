from __future__ import annotations

import json
import subprocess
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Literal, overload

import pytest

from orchestra.conductor.landing.github_pr import (
    GitHubClient,
    GitHubPRError,
    GitHubPRResult,
    open_pull_request,
    wait_for_checks,
)
from orchestra.conductor.landing.land import LandingCheck, dispatch_land
from orchestra.tools import ToolError
from orchestra.tools.github import GitHubCheck, GitHubError, GitHubGh


class FakeGitHub:
    def __init__(self) -> None:
        self.events: list[str] = []
        self.body = ""
        self.check_batches: deque[tuple[GitHubCheck, ...]] = deque()
        self.head = "abc"
        self.heads: deque[str] = deque()
        self.existing: tuple[int, str] | None = None
        self.is_draft = False
        self.draft_sets: list[tuple[int, bool]] = []

    def head_sha(self, number: int) -> str:
        return self.heads.popleft() if self.heads else self.head

    def push_branch(self, remote: str, branch: str) -> None:
        self.events.append(f"push:{remote}:{branch}")

    def find_pull_request(self, head: str) -> tuple[int, str] | None:
        return self.existing

    def pull_request_is_draft(self, number: int) -> bool:
        return self.is_draft

    def set_pull_request_draft(self, number: int, *, draft: bool) -> None:
        self.draft_sets.append((number, draft))
        self.is_draft = draft

    def update_pull_request(self, number: int, title: str, body: str) -> None:
        self.events.append(f"update:{number}:{title}")
        self.body = body

    def create_pull_request(
        self, head: str, base: str, title: str, body: str, *, draft: bool = False
    ) -> tuple[int, str]:
        self.events.append(f"create:{head}:{base}:{title}")
        self.body = body
        return 42, "https://github.com/owner/repo/pull/42"

    def checks(self, number: int) -> tuple[GitHubCheck, ...]:
        self.events.append(f"checks:{number}")
        return self.check_batches.popleft()


class ScriptedGh:
    def __init__(
        self,
        version: str = "gh version 2.50.0 (2024-06-01)\n",
        failures: dict[tuple[str, ...], tuple[int, str]] | None = None,
        responses: dict[tuple[str, ...], str] | None = None,
        missing: bool = False,
        head_oid: str = "",
    ) -> None:
        self.version = version
        self.failures = failures or {}
        self.responses = {("gh", "pr", "list"): "[]", **(responses or {})}
        self.missing = missing
        self.head_oid = head_oid
        self.calls: list[tuple[str, ...]] = []
        self.inputs: list[str | bytes | None] = []

    @overload
    def __call__(
        self,
        argv: Sequence[str],
        *,
        cwd: Path,
        input: str | None,
        timeout: float | None,
        capture_output: bool,
        text: Literal[True],
        check: bool,
        env: Mapping[str, str] | None,
    ) -> subprocess.CompletedProcess[str]: ...

    @overload
    def __call__(
        self,
        argv: Sequence[str],
        *,
        cwd: Path,
        input: bytes | None,
        timeout: float | None,
        capture_output: bool,
        text: Literal[False],
        check: bool,
        env: Mapping[str, str] | None,
    ) -> subprocess.CompletedProcess[bytes]: ...

    def __call__(
        self,
        argv: Sequence[str],
        *,
        cwd: Path,
        input: str | bytes | None,
        timeout: float | None,
        capture_output: bool,
        text: bool,
        check: bool,
        env: Mapping[str, str] | None,
    ) -> subprocess.CompletedProcess[str] | subprocess.CompletedProcess[bytes]:
        key = tuple(argv)
        self.calls.append(key)
        self.inputs.append(input)
        if self.missing:
            raise FileNotFoundError(2, "No such file or directory", "gh")
        if key[1:] == ("--version",):
            return subprocess.CompletedProcess(list(key), 0, self.version, "")
        if "headRefOid" in key:
            return subprocess.CompletedProcess(
                list(key), 0, json.dumps({"headRefOid": self.head_oid}), ""
            )
        for prefix, (code, stderr) in self.failures.items():
            if key[: len(prefix)] == prefix:
                return subprocess.CompletedProcess(list(key), code, "", stderr)
        for prefix, stdout in self.responses.items():
            if key[: len(prefix)] == prefix:
                return subprocess.CompletedProcess(list(key), 0, stdout, "")
        raise AssertionError(f"unscripted call: {list(key)}")


PR_URL = "https://github.com/owner/repo/pull/42"
VIEW_RESPONSE = json.dumps({"number": 42, "url": PR_URL})


def _write_project(root: Path) -> str:
    root.mkdir()
    _git(root, "init", "-q", "-b", "phase/project-config")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "test")
    (root / "orchestra.toml").write_text(
        '[verify.unit]\nrunner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]\n\n'
        '[land]\nadapter = "github-pr"\nmerge = "human"\n',
        encoding="utf-8",
    )
    _git(root, "add", "orchestra.toml")
    _git(root, "commit", "-qm", "phase")
    return _git(root, "rev-parse", "HEAD")


def _git(root: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def _add_origin(root: Path) -> None:
    remote = root.parent / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    _git(root, "remote", "add", "origin", str(remote))


def _open(root: Path, client: GitHubClient) -> GitHubPRResult:
    if isinstance(client, FakeGitHub):
        client.head = _git(root, "rev-parse", "HEAD")
    return open_pull_request(
        root,
        "## Look\nProof packet body\n",
        client=client,
        poll_interval_s=1,
        timeout_s=10,
        sleep=lambda _seconds: None,
        monotonic=lambda: 0,
        base="main",
    )


def _fake_with(batches: list[tuple[GitHubCheck, ...]]) -> FakeGitHub:
    github = FakeGitHub()
    github.check_batches.extend(batches)
    return github


def _wait(
    github: FakeGitHub, *, timeout_s: float = 10, clock: Callable[[], float] | None = None
) -> tuple[tuple[GitHubCheck, ...], list[float]]:
    sleeps: list[float] = []
    checks = wait_for_checks(
        github,
        42,
        head_sha="abc",
        poll_interval_s=2,
        timeout_s=timeout_s,
        sleep=sleeps.append,
        monotonic=clock or (lambda: 0),
    )
    return checks, sleeps


def _ticking_clock(step: float) -> Callable[[], float]:
    now = [0.0]

    def clock() -> float:
        value = now[0]
        now[0] += step
        return value

    return clock


def test_github_pr_omits_packet_diff(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write_project(root)
    github = _fake_with([(GitHubCheck("CI", "completed", "success"),)])

    result = _open(root, github)

    assert github.body == "## Proof packet\n\n### Look\nProof packet body\n"
    assert result.number == 42
    assert result.url.endswith("/pull/42")
    assert github.events[:2] == [
        "push:origin:phase/project-config",
        "create:phase/project-config:main:phase/project-config: phase proof",
    ]


def test_wait_polls_while_no_checks() -> None:
    github = _fake_with([(), (), (GitHubCheck("CI", "completed", "success"),)])

    checks, sleeps = _wait(github)

    assert checks == (GitHubCheck("CI", "completed", "success"),)
    assert sleeps == [2, 2]
    assert github.events == ["checks:42"] * 3


def test_wait_rejects_changed_pull_request_head() -> None:
    github = _fake_with([(GitHubCheck("CI", "completed", "success"),)])
    github.heads.append("def")

    with pytest.raises(GitHubPRError, match="head changed"):
        _wait(github)


def test_wait_polls_while_incomplete() -> None:
    github = _fake_with(
        [
            (GitHubCheck("CI", "completed", "success"), GitHubCheck("Lint", "in_progress", None)),
            (
                GitHubCheck("CI", "completed", "success"),
                GitHubCheck("Lint", "completed", "success"),
            ),
        ]
    )

    checks, sleeps = _wait(github)

    assert all(check.status == "completed" for check in checks)
    assert sleeps == [2]


def test_wait_times_out_naming_pending() -> None:
    pending = (
        GitHubCheck("CI", "completed", "success"),
        GitHubCheck("Lint", "in_progress", None),
        GitHubCheck("Docs", "in_progress", None),
    )
    github = _fake_with([pending] * 20)

    with pytest.raises(TimeoutError, match=r"Lint, Docs") as raised:
        _wait(github, timeout_s=5, clock=_ticking_clock(2))

    assert "CI" not in str(raised.value).split("timeout:")[1]


def test_result_fail_on_bad_conclusion(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write_project(root)
    github = _fake_with(
        [(GitHubCheck("CI", "completed", "success"), GitHubCheck("Lint", "completed", "failure"))]
    )

    result = _open(root, github)

    assert result.result == "fail"
    assert result.checks[1].conclusion == "failure"


def test_result_success_on_good_conclusions(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write_project(root)
    github = _fake_with(
        [
            (
                GitHubCheck("CI", "completed", "success"),
                GitHubCheck("Lint", "completed", "neutral"),
                GitHubCheck("Docs", "completed", "skipped"),
            )
        ]
    )

    assert _open(root, github).result == "success"


def test_github_pr_waits_through_open_pull_request(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write_project(root)
    github = _fake_with([(), (GitHubCheck("CI", "in_progress", None),)])
    github.check_batches.append((GitHubCheck("CI", "completed", "success"),))
    github.head = _git(root, "rev-parse", "HEAD")
    sleeps: list[float] = []

    result = open_pull_request(
        root,
        "proof packet",
        client=github,
        poll_interval_s=2,
        timeout_s=10,
        sleep=sleeps.append,
        monotonic=lambda: 0,
        base="main",
    )

    assert result.result == "success"
    assert sleeps == [2, 2]


def test_github_pr_adapter_runs_through_dispatch_land(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write_project(root)
    _add_origin(root)
    config_path = root / "orchestra.toml"
    config_path.write_text(
        config_path.read_text(encoding="utf-8") + '\n[land.config]\nrepository = "owner/repo"\n',
        encoding="utf-8",
    )
    _git(root, "add", "orchestra.toml")
    _git(root, "commit", "-qm", "configure GitHub adapter")
    run = ScriptedGh(
        head_oid=_git(root, "rev-parse", "HEAD"),
        responses={
            ("gh", "pr", "create"): f"{PR_URL}\n",
            ("gh", "pr", "view"): VIEW_RESPONSE,
            ("gh", "pr", "checks"): json.dumps(
                [{"name": "CI", "state": "FAILURE", "bucket": "fail"}]
            ),
        },
    )
    client = GitHubGh(root, "origin", {"repository": "owner/repo"}, run=run)

    result = dispatch_land(
        root, "proof packet", poll_interval_s=1, timeout_s=10, client=client, base="main"
    )

    assert result.result == "fail"
    assert result.number == 42
    assert result.checks == (LandingCheck("CI", "completed", "failure"),)
    create = next(call for call in run.calls if call[:3] == ("gh", "pr", "create"))
    assert create[-2:] == ("-R", "owner/repo")


def test_adapter_statuses_empty(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write_project(root)
    _add_origin(root)
    run = ScriptedGh(
        head_oid=_git(root, "rev-parse", "HEAD"),
        responses={
            ("gh", "pr", "create"): f"{PR_URL}\n",
            ("gh", "pr", "view"): VIEW_RESPONSE,
            ("gh", "pr", "checks"): json.dumps(
                [{"name": "CI", "state": "SUCCESS", "bucket": "pass"}]
            ),
        },
    )
    client = GitHubGh(root, run=run)

    result = dispatch_land(
        root, "proof packet", poll_interval_s=1, timeout_s=10, client=client, base="main"
    )

    assert result.result == "success"
    assert result.statuses == ()


def test_github_pr_never_merges(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write_project(root)
    github = _fake_with([(GitHubCheck("CI", "completed", "success"),)])

    _open(root, github)

    assert all("merge" not in event for event in github.events)
    assert not hasattr(github, "merge")


def test_github_pr_accepts_auto_merge(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write_project(root)
    config_path = root / "orchestra.toml"
    config_path.write_text(
        config_path.read_text(encoding="utf-8").replace('merge = "human"', 'merge = "auto"'),
        encoding="utf-8",
    )
    _git(root, "add", "orchestra.toml")
    _git(root, "commit", "-qm", "auto merge")

    github = _fake_with([(GitHubCheck("CI", "completed", "success"),)])
    assert _open(root, github).result == "success"


def test_open_pull_request_without_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "repo"
    _write_project(root)
    _add_origin(root)
    for name in ("GITHUB_TOKEN", "GH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    run = ScriptedGh(
        head_oid=_git(root, "rev-parse", "HEAD"),
        responses={
            ("gh", "pr", "create"): f"{PR_URL}\n",
            ("gh", "pr", "view"): VIEW_RESPONSE,
            ("gh", "pr", "checks"): json.dumps(
                [{"name": "CI", "state": "SUCCESS", "bucket": "pass"}]
            ),
        },
    )

    result = _open(root, GitHubGh(root, run=run))

    assert result.number == 42
    assert result.url == PR_URL
    assert result.result == "success"


def test_old_gh_fails_landing(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write_project(root)
    _add_origin(root)

    with pytest.raises(GitHubPRError):
        _open(root, GitHubGh(root, run=ScriptedGh(version="gh version 2.4.0\n")))


def test_old_gh_error_names_versions(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write_project(root)
    _add_origin(root)

    with pytest.raises(GitHubPRError) as raised:
        _open(root, GitHubGh(root, run=ScriptedGh(version="gh version 2.4.0\n")))

    assert "2.4.0" in str(raised.value)
    assert "2.50.0" in str(raised.value)


def test_failing_gh_raises_with_stderr(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write_project(root)
    _add_origin(root)
    run = ScriptedGh(failures={("gh", "pr", "create"): (1, "GraphQL: base branch not found")})

    with pytest.raises(GitHubPRError, match="GraphQL: base branch not found"):
        _open(root, GitHubGh(root, run=run))


def test_missing_gh_raises(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write_project(root)
    _add_origin(root)

    with pytest.raises(GitHubPRError, match="gh"):
        _open(root, GitHubGh(root, run=ScriptedGh(missing=True)))


def test_duplicate_pull_request_carries_url(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write_project(root)
    _add_origin(root)
    stderr = f"a pull request for branch already exists:\n{PR_URL}\n"
    run = ScriptedGh(failures={("gh", "pr", "create"): (1, stderr)})

    with pytest.raises(GitHubPRError) as raised:
        _open(root, GitHubGh(root, run=run))

    assert PR_URL in str(raised.value)


def test_land_pushes_the_branch_before_waiting_for_checks(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write_project(root)
    github = _fake_with([(GitHubCheck("CI", "completed", "success"),)])

    _open(root, github)

    assert github.events[0] == "push:origin:phase/project-config"
    assert github.events.index("push:origin:phase/project-config") < github.events.index(
        "checks:42"
    )


def test_github_pr_publishes_without_polling_when_ci_evidence_is_configured(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write_project(root)
    config = root / "orchestra.toml"
    with config.open("a", encoding="utf-8") as stream:
        stream.write('\n[merge_evidence]\nadapter = "github-actions"\n')
    _git(root, "add", "orchestra.toml")
    _git(root, "commit", "-qm", "Configure merge evidence")
    client = FakeGitHub()

    result = _open(root, client)

    assert result.result == "success"
    assert result.number == 42
    assert result.head_sha == client.head
    assert result.checks == ()
    assert all(not event.startswith("checks:") for event in client.events)


def test_a_ready_pull_request_that_nothing_waited_for_is_pending(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write_project(root)
    client = FakeGitHub()
    client.head = _git(root, "rev-parse", "HEAD")

    result = open_pull_request(
        root,
        "## Look\nProof packet body\n",
        client=client,
        poll_interval_s=1,
        timeout_s=10,
        wait_for_ci=False,
        base="main",
    )

    assert (result.result, result.number, result.checks) == ("pending", 42, ())
    assert all(not event.startswith("checks:") for event in client.events)


def test_a_pending_pull_request_still_has_to_hold_the_published_head(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write_project(root)
    client = FakeGitHub()
    client.head = "other"

    with pytest.raises(GitHubPRError, match="published pull request head is other"):
        open_pull_request(
            root,
            "## Look\nProof packet body\n",
            client=client,
            poll_interval_s=1,
            timeout_s=10,
            wait_for_ci=False,
            base="main",
        )


def test_existing_draft_pull_request_is_marked_ready(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write_project(root)
    github = _fake_with([(GitHubCheck("CI", "completed", "success"),)])
    github.existing = (42, PR_URL)
    github.is_draft = True
    github.head = _git(root, "rev-parse", "HEAD")

    result = open_pull_request(
        root,
        "proof packet",
        description={"problem": "Ship the phase."},
        client=github,
        poll_interval_s=1,
        timeout_s=10,
        sleep=lambda _seconds: None,
        monotonic=lambda: 0,
        base="main",
    )

    assert github.draft_sets == [(42, False)]
    assert "Ship the phase." in github.body
    assert any(event.startswith("update:") for event in github.events)
    assert any(event.startswith("checks:") for event in github.events)
    assert result.draft is False
    assert result.result == "success"


def test_existing_ready_pull_request_is_marked_draft(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write_project(root)
    github = FakeGitHub()
    github.existing = (42, PR_URL)
    github.is_draft = False
    github.head = _git(root, "rev-parse", "HEAD")

    result = open_pull_request(
        root,
        "",
        blocker_section="Circuit breaker tripped.",
        client=github,
        draft=True,
        poll_interval_s=1,
        timeout_s=10,
        sleep=lambda _seconds: None,
        monotonic=lambda: 0,
        base="main",
    )

    assert github.draft_sets == [(42, True)]
    assert "Circuit breaker tripped." in github.body
    assert all(not event.startswith("checks:") for event in github.events)
    assert result.draft is True
    assert result.result == "blocked"


def test_existing_pull_request_matching_draft_state_is_left_unchanged(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write_project(root)
    head = _git(root, "rev-parse", "HEAD")

    ready = _fake_with([(GitHubCheck("CI", "completed", "success"),)])
    ready.existing = (42, PR_URL)
    ready.is_draft = False
    ready.head = head
    ready_result = open_pull_request(
        root,
        "proof packet",
        description={"problem": "Ship the phase."},
        client=ready,
        poll_interval_s=1,
        timeout_s=10,
        sleep=lambda _seconds: None,
        monotonic=lambda: 0,
        base="main",
    )

    assert ready.draft_sets == []
    assert "Ship the phase." in ready.body
    assert ready_result.draft is False
    assert ready_result.result == "success"

    draft = FakeGitHub()
    draft.existing = (42, PR_URL)
    draft.is_draft = True
    draft.head = head
    draft_result = open_pull_request(
        root,
        "",
        blocker_section="still blocked",
        client=draft,
        draft=True,
        poll_interval_s=1,
        timeout_s=10,
        sleep=lambda _seconds: None,
        monotonic=lambda: 0,
        base="main",
    )

    assert draft.draft_sets == []
    assert "still blocked" in draft.body
    assert draft_result.draft is True
    assert draft_result.result == "blocked"


def test_pull_request_is_draft_reads_is_draft(tmp_path: Path) -> None:
    run = ScriptedGh(responses={("gh", "pr", "view"): json.dumps({"isDraft": True})})

    assert GitHubGh(tmp_path, run=run).pull_request_is_draft(42) is True
    assert ("gh", "pr", "view", "42", "--json", "isDraft") in run.calls


def test_pull_request_is_draft_reads_ready(tmp_path: Path) -> None:
    run = ScriptedGh(responses={("gh", "pr", "view"): json.dumps({"isDraft": False})})

    assert GitHubGh(tmp_path, run=run).pull_request_is_draft(7) is False
    assert ("gh", "pr", "view", "7", "--json", "isDraft") in run.calls


@pytest.mark.parametrize(
    "payload",
    ["[]", "null", "{}", '{"isDraft": "yes"}', '{"isDraft": 1}'],
)
def test_pull_request_is_draft_rejects_unexpected_shape(tmp_path: Path, payload: str) -> None:
    run = ScriptedGh(responses={("gh", "pr", "view"): payload})

    with pytest.raises(GitHubError, match="unexpected shape"):
        GitHubGh(tmp_path, run=run).pull_request_is_draft(42)


def test_pull_request_is_draft_rejects_malformed_json(tmp_path: Path) -> None:
    run = ScriptedGh(responses={("gh", "pr", "view"): "{"})

    with pytest.raises(ToolError, match="invalid JSON"):
        GitHubGh(tmp_path, run=run).pull_request_is_draft(42)


def test_set_pull_request_draft_marks_ready(tmp_path: Path) -> None:
    run = ScriptedGh(responses={("gh", "pr", "ready"): ""})

    GitHubGh(tmp_path, run=run).set_pull_request_draft(42, draft=False)

    assert ("gh", "pr", "ready", "42") in run.calls
    assert all("--undo" not in call for call in run.calls)


def test_set_pull_request_draft_marks_draft(tmp_path: Path) -> None:
    run = ScriptedGh(responses={("gh", "pr", "ready"): ""})

    GitHubGh(tmp_path, run=run).set_pull_request_draft(42, draft=True)

    assert ("gh", "pr", "ready", "--undo", "42") in run.calls


def test_pull_request_details_in_one_read(tmp_path: Path) -> None:
    response = json.dumps(
        {
            "number": 42,
            "url": PR_URL,
            "state": "OPEN",
            "isDraft": False,
            "mergedAt": None,
            "headRefName": "phase/example",
            "headRefOid": "a" * 40,
            "isCrossRepository": False,
            "title": "feat: add filters",
            "additions": 120,
            "deletions": 14,
            "baseRefName": "main",
            "baseRefOid": "b" * 40,
            "mergeable": "MERGEABLE",
        }
    )
    view = ("gh", "pr", "view", "42", "--json")
    run = ScriptedGh(responses={view: response})
    pull = GitHubGh(tmp_path, run=run).pull_request_details(42)
    assert (pull.head_sha, pull.base_sha, pull.mergeable) == ("a" * 40, "b" * 40, "MERGEABLE")
    assert [call[:5] for call in run.calls if call[1] == "pr"] == [view]


def test_github_actions_and_head_guarded_squash(tmp_path: Path) -> None:
    rerun = ("gh", "run", "rerun", "42", "--failed", "-R", "owner/repo")
    log = ("gh", "run", "view", "--job", "43", "--log-failed", "-R", "owner/repo")
    merge = ("gh", "api", "repos/owner/repo/pulls/7/merge", "--method", "PUT", "--input", "-")
    run = ScriptedGh(responses={rerun: "", log: "failure", merge: '{"merged": true}'})
    gh = GitHubGh(tmp_path, adapter_config={"repository": "owner/repo"}, run=run)
    gh.rerun_failed_jobs(42)
    assert gh.failed_check_log(43) == "failure"
    head = "a" * 40
    gh.squash_merge(7, head)
    gh.merge_commit(7, head)
    assert run.calls[1:] == [rerun, log, merge, merge]
    assert run.inputs[-2] == json.dumps({"sha": head, "merge_method": "squash"})
    assert run.inputs[-1] == json.dumps({"sha": head, "merge_method": "merge"})
