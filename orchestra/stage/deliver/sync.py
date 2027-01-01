"""Bring origin/main into a milestone branch through a merge-commit pull request."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol, TextIO, runtime_checkable

from orchestra.conductor.agents.ledger import Clock, Ledger, ledger_path
from orchestra.conductor.landing.landing import MILESTONE_PREFIX, update_milestone_branch
from orchestra.conductor.landing.merge_evidence import (
    EvidenceError,
    ci_issues,
    collect_evidence,
)
from orchestra.config.project_config import DeliverSettings, ProjectConfig
from orchestra.config.resolve import resolve_worktree
from orchestra.stage import plan_review
from orchestra.stage.deliver import prompts
from orchestra.stage.deliver.build_loop import resolve_conflict
from orchestra.stage.deliver.context import JobFailed, JobLoop
from orchestra.stage.deliver.finish import ClientFor
from orchestra.stage.deliver.progress import ReviewProgress
from orchestra.stage.deliver.routing import (
    AdapterFor,
    RoutedResult,
    Router,
    RunnerFlags,
    Sleep,
    role_route,
)
from orchestra.tools.errors import ToolError
from orchestra.tools.git import Git
from orchestra.tools.github import GitHubPullRequest, GitHubPullRequestDetails

SyncState = Literal["current", "merged", "stopped"]
SyncReason = Literal["sync-conflict", "sync-failed", "sync-stale"]
_MAIN = "main"
_REMOTE = "origin"


@dataclass(frozen=True)
class SyncResult:
    state: SyncState
    url: str = ""
    reason: SyncReason | Literal[""] = ""
    detail: str = ""


@runtime_checkable
class SyncClient(Protocol):
    def push_branch(self, remote: str, branch: str) -> None: ...
    def find_pull_request(self, head: str) -> tuple[int, str] | None: ...
    def list_pull_requests(self) -> tuple[GitHubPullRequest, ...]: ...
    def create_pull_request(
        self, head: str, base: str, title: str, body: str, *, draft: bool = False
    ) -> tuple[int, str]: ...
    def pull_request_details(self, number: int) -> GitHubPullRequestDetails: ...
    def merge_commit(self, number: int, expected_head: str) -> None: ...
    def merge_commit_sha(self, number: int) -> str: ...


def sync_client(client_for: ClientFor, root: Path) -> SyncClient:
    client = client_for(root)
    if not isinstance(client, SyncClient):
        raise JobFailed("the pull request client does not support milestone sync")
    return client


def _stopped(reason: SyncReason, detail: str, url: str = "") -> SyncResult:
    return SyncResult("stopped", url, reason, detail)


def _milestone_branch(slug: str) -> str:
    return f"{MILESTONE_PREFIX}{slug}"


def _sync_branch(slug: str, main_tip: str) -> str:
    return f"sync/{slug}-{main_tip[:12]}"


def _sync_directory(repo: Path, slug: str) -> Path:
    return Git(repo).common_dir() / "orchestra" / "milestone" / slug / "sync"


def _listed_pull_request(client: SyncClient, head: str) -> GitHubPullRequest | None:
    matches = [found for found in client.list_pull_requests() if found.head_branch == head]
    for state in ("MERGED", "OPEN", "CLOSED"):
        for found in matches:
            if found.state == state:
                return found
    return None


def _remove_tree(git: Git, tree: Path) -> None:
    listing = git.run("worktree", "list", "--porcelain", "-z")
    if listing.returncode:
        return
    if f"worktree {tree}" in listing.stdout.split("\0"):
        git.run("worktree", "remove", "--force", str(tree))


def _cleanup(repo: Path, tree: Path, branch: str) -> None:
    git = Git(repo)
    if tree.exists():
        tree_git = Git(tree)
        if tree_git.resolve("MERGE_HEAD") is not None:
            tree_git.run("merge", "--abort")
    _remove_tree(git, tree)
    if git.branch_tip(branch) is not None:
        git.delete_branch(branch)


def _abort_merge(tree: Path) -> None:
    git = Git(tree)
    if git.resolve("MERGE_HEAD") is not None:
        git.text("merge", "--abort")


def _origin_tip(git: Git, branch: str) -> str | None:
    git.run("fetch", "--no-tags", _REMOTE, branch)
    return git.resolve(f"{_REMOTE}/{branch}")


def _local_matches_origin(repo: Path, branch: str) -> str | None:
    git = Git(repo)
    local = git.branch_tip(branch)
    remote = _origin_tip(git, branch)
    if local is None or remote is None or local != remote:
        return f"local {branch} does not equal {_REMOTE}"
    return None


def _pushed_branch_tip(git: Git, branch: str) -> str | None:
    listing = git.text("ls-remote", "--heads", _REMOTE, f"refs/heads/{branch}")
    if not listing:
        return None
    git.text("fetch", "--no-tags", _REMOTE, f"refs/heads/{branch}")
    return git.resolve("FETCH_HEAD")


def _continues(git: Git, pushed: str, milestone_tip: str, main_tip: str) -> bool:
    if pushed == main_tip:
        return git.is_ancestor(milestone_tip, main_tip)
    parents = git.text("rev-list", "--parents", "-n", "1", pushed).split()[1:]
    return parents[:1] == [milestone_tip] and git.is_ancestor(main_tip, pushed)


def _finish_merge(repo: Path, branch: str, url: str, main_tip: str) -> SyncResult:
    if problem := update_milestone_branch(repo, branch):
        return _stopped("sync-failed", problem, url)
    if problem := _local_matches_origin(repo, branch):
        return _stopped("sync-failed", problem, url)
    git = Git(repo)
    tip = git.branch_tip(branch)
    if tip is None or not git.is_ancestor(main_tip, tip):
        return _stopped("sync-failed", f"{branch} does not contain {_MAIN}", url)
    return SyncResult("merged", url)


def _repair_conflict(
    repo: Path,
    slug: str,
    tree: Path,
    files: tuple[str, ...],
    *,
    flags: RunnerFlags,
    stream: TextIO,
    adapter_for: AdapterFor,
    clock: Clock,
    sleep: Sleep,
) -> str | None:
    directory = _sync_directory(repo, slug)
    agents = plan_review.checked_agents(tree, repo, flags)
    settings = resolve_worktree(tree, repo).deliver
    progress = ReviewProgress(directory, stream, repo=repo, phase=slug)
    router = Router(
        agents,
        Ledger(ledger_path(repo), clock),
        adapter_for,
        clock,
        sleep=sleep,
        flags=flags,
        progress=progress,
    )
    loop = JobLoop(
        router,
        settings,
        progress,
        slug,
        attempt_limit=1,
        include_ignored=True,
        trusted_base=Git(tree).head(),
    )
    name = prompts.base_job_name(_MAIN)
    prompt = prompts.resolve_prompt(tree, _MAIN, files, (), from_base=True)
    route = role_route(agents, "repair")

    def run_job() -> RoutedResult:
        return loop.run("resolve", name, prompt, tree, route=route)

    try:
        stop = resolve_conflict(progress, name, files, tree, prompt, run_job)
        if stop:
            return stop.text
        checked = Git(tree).run("diff", "--cached", "--check", "--", *files)
        if checked.returncode:
            return (
                f"merge of {_MAIN} still has invalid changes: "
                + (checked.stdout or checked.stderr).strip()
            )
        Git(tree).text("commit", "--no-edit")
    except JobFailed as error:
        return str(error)
    finally:
        _abort_merge(tree)
    return None


def _prepare_branch(
    repo: Path,
    slug: str,
    milestone_tip: str,
    main_tip: str,
    branch: str,
    tree: Path,
    *,
    flags: RunnerFlags,
    stream: TextIO,
    adapter_for: AdapterFor,
    clock: Clock,
    sleep: Sleep,
) -> SyncResult | None:
    git = Git(repo)
    _cleanup(repo, tree, branch)
    tree.parent.mkdir(parents=True, exist_ok=True)
    git.create_branch(branch, milestone_tip)
    git.add_worktree(tree, branch)
    merged = Git(tree).merge(main_tip)
    if merged.clean:
        return None
    if not merged.unmerged:
        _abort_merge(tree)
        return _stopped("sync-failed", f"merging {_MAIN} failed: {merged.output}")
    if problem := _repair_conflict(
        repo,
        slug,
        tree,
        merged.unmerged,
        flags=flags,
        stream=stream,
        adapter_for=adapter_for,
        clock=clock,
        sleep=sleep,
    ):
        return _stopped("sync-conflict", problem)
    return None


def _check_detail(issues: list[str]) -> str:
    return "; ".join(issues)


def _wait_for_checks(
    repo: Path,
    client: SyncClient,
    pull: GitHubPullRequestDetails,
    started: str,
    settings: DeliverSettings,
    config: ProjectConfig,
    *,
    clock: Clock,
    sleep: Sleep,
) -> SyncResult | GitHubPullRequestDetails:
    deadline = clock() + config.merge_timeout_s
    current = pull
    while True:
        current = client.pull_request_details(current.number)
        if current.state == "MERGED":
            return current
        if current.state != "OPEN" or current.is_draft:
            return _stopped("sync-failed", "the sync pull request is closed", current.url)
        if current.base_sha != started:
            return _stopped(
                "sync-stale",
                f"milestone tip moved from {started} to {current.base_sha}",
                current.url,
            )
        try:
            snapshot = collect_evidence(repo, current.url, config)
        except EvidenceError as error:
            return _stopped("sync-failed", str(error), current.url)
        issues = ci_issues(snapshot)
        failed = [issue.detail for issue in issues if issue.kind == "ci-failed"]
        if failed:
            return _stopped("sync-failed", _check_detail(failed), current.url)
        unread = [issue.detail for issue in issues if issue.kind in ("ci-unreadable", "ci-stale")]
        if unread:
            return _stopped("sync-failed", _check_detail(unread), current.url)
        waiting = [issue.detail for issue in issues if issue.kind in ("ci-pending", "ci-missing")]
        if current.mergeable == "UNKNOWN":
            waiting.append("GitHub did not determine mergeability")
        if current.mergeable == "CONFLICTING":
            return _stopped("sync-conflict", "the sync pull request conflicts", current.url)
        if not waiting and not issues:
            return current
        remaining = deadline - clock()
        if remaining <= 0:
            detail = _check_detail(waiting) if waiting else "required checks timed out"
            return _stopped("sync-failed", detail, current.url)
        sleep(min(settings.poll_interval_s, remaining))


def _merge_pull_request(
    client: SyncClient, pull: GitHubPullRequestDetails, started: str
) -> SyncResult | None:
    latest = client.pull_request_details(pull.number)
    if latest.state == "MERGED":
        return None
    if latest.state != "OPEN":
        return _stopped("sync-failed", "the sync pull request is closed", latest.url)
    if latest.base_sha != started:
        return _stopped(
            "sync-stale",
            f"milestone tip moved from {started} to {latest.base_sha}",
            latest.url,
        )
    try:
        client.merge_commit(latest.number, latest.head_sha)
    except ToolError:
        current = client.pull_request_details(latest.number)
        if current.state == "MERGED":
            return None
        if current.base_sha != started:
            return _stopped(
                "sync-stale",
                f"milestone tip moved from {started} to {current.base_sha}",
                current.url,
            )
        raise
    merged = client.pull_request_details(latest.number)
    if merged.state != "MERGED":
        return _stopped("sync-failed", "GitHub did not merge the pull request", latest.url)
    return None


def sync_main(
    repo: Path,
    slug: str,
    *,
    flags: RunnerFlags,
    stream: TextIO,
    client_for: ClientFor,
    adapter_for: AdapterFor,
    clock: Clock,
    sleep: Sleep,
) -> SyncResult:
    """Bring origin/main into milestone/<slug> and return the sync result."""
    branch = _milestone_branch(slug)
    if problem := update_milestone_branch(repo, branch):
        return _stopped("sync-failed", problem)
    git = Git(repo)
    git.text("fetch", "--no-tags", _REMOTE, _MAIN)
    main_tip = git.resolve(f"{_REMOTE}/{_MAIN}")
    milestone_tip = git.branch_tip(branch)
    if main_tip is None:
        return _stopped("sync-failed", f"{_REMOTE}/{_MAIN} is missing")
    if milestone_tip is None:
        return _stopped("sync-failed", f"{branch} is missing")
    if git.is_ancestor(main_tip, milestone_tip):
        return SyncResult("current")

    client = sync_client(client_for, repo)
    head = _sync_branch(slug, main_tip)
    listed = _listed_pull_request(client, head)
    tree = _sync_directory(repo, slug) / "tree"
    try:
        if listed is not None and listed.state == "CLOSED":
            return _stopped("sync-failed", "the sync pull request is closed", listed.url)
        if listed is not None and listed.state == "MERGED":
            return _finish_merge(repo, branch, listed.url, main_tip)

        if listed is None:
            pushed = _pushed_branch_tip(git, head)
            if pushed is None:
                if stopped := _prepare_branch(
                    repo,
                    slug,
                    milestone_tip,
                    main_tip,
                    head,
                    tree,
                    flags=flags,
                    stream=stream,
                    adapter_for=adapter_for,
                    clock=clock,
                    sleep=sleep,
                ):
                    return stopped
                client.push_branch(_REMOTE, head)
            elif not _continues(git, pushed, milestone_tip, main_tip):
                return _stopped(
                    "sync-stale",
                    f"{_REMOTE}/{head} does not merge {_MAIN} into {milestone_tip}",
                )
            title = f"sync {_MAIN} into {branch}"
            body = f"Merge `{_MAIN}` into `{branch}`."
            number, _created_url = client.create_pull_request(head, branch, title, body)
        else:
            number = listed.number

        pull = client.pull_request_details(number)
        if pull.state == "MERGED":
            return _finish_merge(repo, branch, pull.url, main_tip)
        if pull.state != "OPEN":
            return _stopped("sync-failed", "the sync pull request is closed", pull.url)
        if pull.base_sha != milestone_tip:
            return _stopped(
                "sync-stale",
                f"milestone tip moved from {milestone_tip} to {pull.base_sha}",
                pull.url,
            )
        resolved = resolve_worktree(repo, repo)
        config = resolved.project
        waited = _wait_for_checks(
            repo,
            client,
            pull,
            milestone_tip,
            config.deliver,
            config,
            clock=clock,
            sleep=sleep,
        )
        if isinstance(waited, SyncResult):
            return waited
        if waited.state == "MERGED":
            return _finish_merge(repo, branch, waited.url, main_tip)
        if stopped := _merge_pull_request(client, waited, milestone_tip):
            return stopped
        return _finish_merge(repo, branch, waited.url, main_tip)
    finally:
        _cleanup(repo, tree, head)
