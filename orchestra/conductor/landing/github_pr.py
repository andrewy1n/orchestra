"""GitHub pull-request landing adapter."""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from orchestra.conductor.landing.landing import ChangeArea, pull_request_body
from orchestra.config.project_config import load_project_config
from orchestra.tools import Git, ToolError
from orchestra.tools.errors import OrchestraError
from orchestra.tools.github import (
    GitHubCheck,
    GitHubError,
    GitHubGh,
    conclusion_passes,
    git_error_message,
)


@dataclass(frozen=True)
class GitHubPRResult:
    number: int
    url: str
    head_sha: str
    checks: tuple[GitHubCheck, ...]
    statuses: tuple[str, ...]
    result: str
    draft: bool = False


class GitHubPRError(OrchestraError, RuntimeError):
    """GitHub pull-request creation or CI polling failed."""


class GitHubClient(Protocol):
    def push_branch(self, remote: str, branch: str) -> None: ...

    def find_pull_request(self, head: str) -> tuple[int, str] | None: ...

    def create_pull_request(
        self, head: str, base: str, title: str, body: str, *, draft: bool = False
    ) -> tuple[int, str]: ...

    def update_pull_request(self, number: int, title: str, body: str) -> None: ...

    def pull_request_is_draft(self, number: int) -> bool: ...

    def set_pull_request_draft(self, number: int, *, draft: bool) -> None: ...

    def head_sha(self, number: int) -> str: ...

    def checks(self, number: int) -> tuple[GitHubCheck, ...]: ...


class DirtyTreeError(GitHubPRError):
    pass


def require_clean_tree(root: Path) -> None:
    try:
        dirty = Git(root).status_porcelain()
    except ToolError as error:
        raise GitHubPRError(git_error_message(error)) from error
    if dirty:
        raise DirtyTreeError("the phase branch must be clean before opening a pull request")


def open_pull_request(
    root: Path | str,
    proof_packet: str,
    *,
    base: str,
    remote: str = "origin",
    title: str | None = None,
    description: Mapping[str, str] | None = None,
    poll_interval_s: float = 10,
    timeout_s: float = 1800,
    draft: bool = False,
    contract_deviations: Sequence[str] = (),
    stabilize_log: str = "",
    blocker_section: str = "",
    visual_section: str = "",
    change_map: Sequence[ChangeArea] = (),
    client: GitHubClient,
    sleep: Callable[[float], None] | None = None,
    monotonic: Callable[[], float] | None = None,
    wait_for_ci: bool = True,
) -> GitHubPRResult:
    """Publish a committed branch and wait for CI if merge_evidence is unset (unless draft)."""
    project_root = Path(root)
    config = load_project_config(project_root)
    if not draft and not proof_packet.strip():
        raise GitHubPRError("a phase proof packet is required to open a pull request")
    if draft and not proof_packet.strip() and not blocker_section.strip():
        raise GitHubPRError("a draft pull request requires blocker details or a proof packet")
    if not math.isfinite(poll_interval_s) or poll_interval_s <= 0:
        raise GitHubPRError("CI polling interval must be a positive finite number")
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        raise GitHubPRError("CI timeout must be a positive finite number")

    git = Git(project_root)
    try:
        branch = git.current_branch()
        head_sha = git.head()
    except ToolError as error:
        raise GitHubPRError(git_error_message(error)) from error
    if not draft:
        require_clean_tree(project_root)

    pr_title = title or f"{branch}: phase proof"
    sleep_fn = sleep if sleep is not None else time.sleep
    monotonic_fn = monotonic if monotonic is not None else time.monotonic
    try:
        client.push_branch(remote, branch)
        existing = client.find_pull_request(branch)
        body = pull_request_body(
            description or {},
            proof_packet,
            contract_deviations=contract_deviations,
            stabilize_log=stabilize_log,
            blocker_section=blocker_section,
            visual_section=visual_section,
            change_map=change_map,
        )
        if existing is None:
            if draft:
                number, url = client.create_pull_request(branch, base, pr_title, body, draft=True)
            else:
                number, url = client.create_pull_request(branch, base, pr_title, body)
        else:
            number, url = existing
            if client.pull_request_is_draft(number) != draft:
                client.set_pull_request_draft(number, draft=draft)
            if (
                description
                or blocker_section
                or contract_deviations
                or stabilize_log
                or visual_section
            ):
                client.update_pull_request(number, pr_title, body)
        unwaited = not wait_for_ci and config.merge_evidence_adapter is None
        if draft:
            checks: tuple[GitHubCheck, ...] = ()
        elif config.merge_evidence_adapter is not None or unwaited:
            current = client.head_sha(number)
            if current != head_sha:
                raise GitHubPRError(
                    f"published pull request head is {current}, expected {head_sha}"
                )
            checks = ()
        else:
            checks = wait_for_checks(
                client,
                number,
                head_sha=head_sha,
                poll_interval_s=poll_interval_s,
                timeout_s=timeout_s,
                sleep=sleep_fn,
                monotonic=monotonic_fn,
            )
    except ToolError as error:
        raise GitHubPRError(str(error)) from error
    return GitHubPRResult(
        number=number,
        url=url,
        head_sha=head_sha,
        checks=checks,
        statuses=(),
        result="blocked" if draft else "pending" if unwaited else _final_result(checks),
        draft=draft,
    )


def github_client(root: Path, remote: str = "origin") -> GitHubGh:
    try:
        return GitHubGh(root, remote, load_project_config(root).land_config)
    except GitHubError as error:
        raise GitHubPRError(f"land.config.repository: {error}") from error


def wait_for_checks(
    client: GitHubClient,
    number: int,
    *,
    head_sha: str,
    poll_interval_s: float,
    timeout_s: float,
    sleep: Callable[[float], None],
    monotonic: Callable[[], float],
) -> tuple[GitHubCheck, ...]:
    deadline = monotonic() + timeout_s
    while True:
        checks = client.checks(number)
        current = client.head_sha(number)
        if current != head_sha:
            raise GitHubPRError(
                f"pull request head changed from {head_sha} to {current} while waiting for checks"
            )
        if checks and all(check.status == "completed" for check in checks):
            return checks
        remaining = deadline - monotonic()
        if remaining <= 0:
            pending = [check.name for check in checks if check.status != "completed"]
            raise TimeoutError(
                "GitHub checks did not complete before timeout: " + ", ".join(pending)
            )
        sleep(min(poll_interval_s, remaining))


def _final_result(checks: Sequence[GitHubCheck]) -> str:
    failed = any(not conclusion_passes(check.conclusion) for check in checks)
    return "fail" if failed else "success"
