from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

from orchestra.tools.cli_tool import CliTool, JsonValue, RunFn, run_subprocess
from orchestra.tools.errors import ToolError, ToolNotFoundError
from orchestra.tools.git import Git
from orchestra.tools.version import Version


class GitHubError(ToolError):
    def __init__(
        self,
        message: str,
        argv: Sequence[str] = (),
        returncode: int | None = None,
        stderr: str = "",
    ) -> None:
        super().__init__(message, argv, returncode, stderr)


_PASSING_CONCLUSIONS = ("success", "neutral", "skipped")


def conclusion_passes(conclusion: object) -> bool:
    return conclusion in _PASSING_CONCLUSIONS


@dataclass(frozen=True)
class GitHubCheck:
    name: str
    status: str
    conclusion: str | None


@dataclass(frozen=True)
class GitHubRun:
    number: int
    status: str
    conclusion: str | None = None
    url: str = ""


@dataclass(frozen=True)
class GitHubJob:
    name: str
    status: str
    conclusion: str | None = None


@dataclass(frozen=True)
class GitHubArtifact:
    name: str
    expired: bool


@dataclass(frozen=True)
class GitHubPullRequest:
    number: int
    url: str
    state: Literal["OPEN", "CLOSED", "MERGED"]
    is_draft: bool
    merged_at: datetime | None
    head_branch: str
    head_sha: str
    title: str
    additions: int
    deletions: int


@dataclass(frozen=True)
class GitHubPullRequestDetails:
    number: int
    url: str
    state: Literal["OPEN", "CLOSED", "MERGED"]
    is_draft: bool
    head_sha: str
    base_branch: str
    base_sha: str
    mergeable: Literal["MERGEABLE", "CONFLICTING", "UNKNOWN"]


def git_error_message(error: ToolError) -> str:
    if isinstance(error, ToolNotFoundError):
        return "git executable not found"
    return error.stderr.strip() or str(error)


_REPOSITORY = re.compile(r"[^/\s]+/[^/\s]+")

_LIST_LIMIT = 100
_PULL_REQUEST_LIMIT = 200
_PULL_REQUEST_FIELDS = (
    "number,state,isDraft,mergedAt,url,headRefName,headRefOid,isCrossRepository,"
    "title,additions,deletions"
)
PULL_REQUEST_DETAIL_FIELDS = f"{_PULL_REQUEST_FIELDS},baseRefName,baseRefOid,mergeable"

_BUCKET_STATES: dict[str, tuple[str, str | None]] = {
    "pass": ("completed", "success"),
    "fail": ("completed", "failure"),
    "pending": ("in_progress", None),
    "skipping": ("completed", "skipped"),
    "cancel": ("completed", "cancelled"),
}


def _unexpected_list() -> GitHubError:
    return GitHubError("gh pr list returned an unexpected shape")


def _merge_time(value: JsonValue) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise _unexpected_list()
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise _unexpected_list() from error


def _line_count(value: JsonValue) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise _unexpected_list()
    return value


def _listed_pull_request(item: JsonValue) -> tuple[GitHubPullRequest, bool]:
    if not isinstance(item, dict) or "mergedAt" not in item:
        raise _unexpected_list()
    match item.get("state"):
        case "OPEN":
            state = "OPEN"
        case "CLOSED":
            state = "CLOSED"
        case "MERGED":
            state = "MERGED"
        case _:
            raise _unexpected_list()
    number = item.get("number")
    url = item.get("url")
    is_draft = item.get("isDraft")
    branch = item.get("headRefName")
    sha = item.get("headRefOid")
    cross_repository = item.get("isCrossRepository")
    title = item.get("title")
    if (
        isinstance(number, bool)
        or not isinstance(number, int)
        or not isinstance(url, str)
        or not isinstance(is_draft, bool)
        or not isinstance(branch, str)
        or not isinstance(sha, str)
        or not isinstance(cross_repository, bool)
        or not isinstance(title, str)
    ):
        raise _unexpected_list()
    merged_at = _merge_time(item["mergedAt"])
    found = GitHubPullRequest(
        number=number,
        url=url,
        state=state,
        is_draft=is_draft,
        merged_at=merged_at,
        head_branch=branch,
        head_sha=sha,
        title=title,
        additions=_line_count(item.get("additions")),
        deletions=_line_count(item.get("deletions")),
    )
    return found, cross_repository


class GitHubGh(CliTool):
    executable = "gh"
    min_version = Version(2, 50)

    def __init__(
        self,
        root: Path,
        remote: str = "origin",
        adapter_config: Mapping[str, object] | None = None,
        *,
        run: RunFn = run_subprocess,
        timeout: float | None = 30.0,
    ) -> None:
        super().__init__(root, run=run, timeout=timeout)
        self.root = root
        self.remote = remote
        repository = (adapter_config or {}).get("repository")
        if repository is not None and (
            not isinstance(repository, str) or not _REPOSITORY.fullmatch(repository)
        ):
            raise GitHubError("repository must use owner/repository format")
        self._repository: str | None = repository

    def push_branch(self, remote: str, branch: str) -> None:
        self._check_version()
        try:
            Git(self.root).push(remote, branch)
        except ToolError as error:
            raise GitHubError(git_error_message(error), error.argv, error.returncode, "") from error

    def _repository_flags(self) -> list[str]:
        return ["-R", self._repository] if self._repository else []

    def _api_repository(self) -> str:
        return f"repos/{self._repository or '{owner}/{repo}'}"

    def account_login(self) -> str:
        data = self._json("api", "user")
        login = data.get("login") if isinstance(data, dict) else None
        if not isinstance(login, str) or not login:
            raise GitHubError("gh api user returned no login")
        return login

    def _api_pages(self, path: str) -> tuple[dict[str, JsonValue], ...]:
        pages = self._json("api", path, "--paginate", "--slurp")
        if not isinstance(pages, list):
            raise GitHubError(f"gh api {path} returned an unexpected page list")
        rows: list[dict[str, JsonValue]] = []
        for page in pages:
            if not isinstance(page, list):
                raise GitHubError(f"gh api {path} returned an unexpected page")
            for row in page:
                if not isinstance(row, dict):
                    raise GitHubError(f"gh api {path} returned an unexpected row")
                rows.append(row)
        return tuple(rows)

    def list_review_comments(self, number: int) -> tuple[dict[str, JsonValue], ...]:
        return self._api_pages(f"{self._api_repository()}/pulls/{number}/comments")

    def list_conversation_comments(self, number: int) -> tuple[dict[str, JsonValue], ...]:
        return self._api_pages(f"{self._api_repository()}/issues/{number}/comments")

    def list_reviews(self, number: int) -> tuple[dict[str, JsonValue], ...]:
        return self._api_pages(f"{self._api_repository()}/pulls/{number}/reviews")

    def _write_api_body(self, path: str, method: Literal["POST", "PATCH"], body: str) -> None:
        self._text(
            "api", path, "--method", method, "--input", "-", input=json.dumps({"body": body})
        )

    def reply_to_review_comment(self, number: int, top_level_comment_id: int, body: str) -> None:
        path = f"{self._api_repository()}/pulls/{number}/comments/{top_level_comment_id}/replies"
        self._write_api_body(path, "POST", body)

    def post_conversation_comment(self, number: int, body: str) -> None:
        self._write_api_body(f"{self._api_repository()}/issues/{number}/comments", "POST", body)

    def pull_request_body(self, number: int) -> str:
        path = f"{self._api_repository()}/pulls/{number}"
        data = self._json("api", path)
        if isinstance(data, dict) and "body" in data:
            body = data["body"]
            if body is None:
                return ""
            if isinstance(body, str):
                return body
        raise GitHubError(f"gh api {path} returned an unexpected pull request body")

    def update_pull_request_body(self, number: int, body: str) -> None:
        self._write_api_body(f"{self._api_repository()}/pulls/{number}", "PATCH", body)

    def find_pull_request(self, head: str) -> tuple[int, str] | None:
        data = self._json(
            "pr",
            "list",
            "--head",
            head,
            "--state",
            "open",
            "--json",
            "number,url",
            *self._repository_flags(),
        )
        if not isinstance(data, list):
            raise GitHubError("gh pr list returned an unexpected shape")
        if not data:
            return None
        found = data[0]
        number = found.get("number") if isinstance(found, dict) else None
        url = found.get("url") if isinstance(found, dict) else None
        if isinstance(number, bool) or not isinstance(number, int) or not isinstance(url, str):
            raise GitHubError("gh pr list returned an unexpected shape")
        return number, url

    def list_pull_requests(self) -> tuple[GitHubPullRequest, ...]:
        """Return the newest pull requests in any state, without those from other repositories."""
        data = self._json(
            "pr",
            "list",
            "--state",
            "all",
            "--limit",
            str(_PULL_REQUEST_LIMIT),
            "--json",
            _PULL_REQUEST_FIELDS,
            *self._repository_flags(),
        )
        if not isinstance(data, list):
            raise _unexpected_list()
        listed = [_listed_pull_request(item) for item in data]
        return tuple(found for found, cross_repository in listed if not cross_repository)

    def create_pull_request(
        self, head: str, base: str, title: str, body: str, *, draft: bool = False
    ) -> tuple[int, str]:
        draft_flags = ["--draft"] if draft else []
        output = self._text(
            "pr",
            "create",
            "--base",
            base,
            "--head",
            head,
            "--title",
            title,
            "--body-file",
            "-",
            *draft_flags,
            *self._repository_flags(),
            input=body,
        )
        lines = [line.strip() for line in output.splitlines() if line.strip()]
        if not lines:
            raise GitHubError("gh pr create printed no pull request URL")
        return self.pull_request(lines[-1])

    def update_pull_request(self, number: int, title: str, body: str) -> None:
        self._text(
            "pr",
            "edit",
            str(number),
            "--title",
            title,
            "--body-file",
            "-",
            *self._repository_flags(),
            input=body,
        )

    def pull_request_is_draft(self, number: int) -> bool:
        data = self._json("pr", "view", str(number), "--json", "isDraft", *self._repository_flags())
        is_draft = data.get("isDraft") if isinstance(data, dict) else None
        if not isinstance(is_draft, bool):
            raise GitHubError("gh pr view returned an unexpected shape")
        return is_draft

    def set_pull_request_draft(self, number: int, *, draft: bool) -> None:
        if draft:
            self._text("pr", "ready", "--undo", str(number), *self._repository_flags())
        else:
            self._text("pr", "ready", str(number), *self._repository_flags())

    def pull_request(self, ref: str) -> tuple[int, str]:
        data = self._json("pr", "view", ref, "--json", "number,url", *self._repository_flags())
        if not isinstance(data, dict):
            raise GitHubError("gh pr view returned an unexpected shape")
        number = data.get("number")
        url = data.get("url")
        if isinstance(number, bool) or not isinstance(number, int) or not isinstance(url, str):
            raise GitHubError("gh pr view returned an unexpected shape")
        return number, url

    def pull_request_details(self, number: int) -> GitHubPullRequestDetails:
        fields = PULL_REQUEST_DETAIL_FIELDS
        data = self._json("pr", "view", str(number), "--json", fields, *self._repository_flags())
        return self.parse_pull_request_details(number, data)

    @staticmethod
    def parse_pull_request_details(number: int, data: JsonValue) -> GitHubPullRequestDetails:
        if not isinstance(data, dict):
            raise GitHubError("gh pr view returned an unexpected shape")
        try:
            pull, cross_repository = _listed_pull_request(data)
        except GitHubError as error:
            raise GitHubError("gh pr view returned an unexpected shape") from error
        base_branch = data.get("baseRefName")
        base_sha = data.get("baseRefOid")
        mergeable = data.get("mergeable")
        if (
            pull.number != number
            or cross_repository
            or not pull.url
            or not pull.head_sha
            or not isinstance(base_branch, str)
            or not base_branch
            or not isinstance(base_sha, str)
            or not base_sha
            or not isinstance(mergeable, str)
            or (mergeable != "MERGEABLE" and mergeable != "CONFLICTING" and mergeable != "UNKNOWN")
        ):
            raise GitHubError("gh pr view returned invalid pull request details")
        return GitHubPullRequestDetails(
            pull.number,
            pull.url,
            pull.state,
            pull.is_draft,
            pull.head_sha,
            base_branch,
            base_sha,
            mergeable,
        )

    def rerun_failed_jobs(self, run_number: int) -> None:
        self._text("run", "rerun", str(run_number), "--failed", *self._repository_flags())

    def failed_check_log(self, job_number: int) -> str:
        return self._text(
            "run", "view", "--job", str(job_number), "--log-failed", *self._repository_flags()
        )

    def squash_merge(self, number: int, expected_head: str) -> None:
        if not expected_head:
            raise GitHubError("an expected pull request head is required for squash merge")
        path = f"{self._api_repository()}/pulls/{number}/merge"
        data = self._json(
            "api",
            path,
            "--method",
            "PUT",
            "--input",
            "-",
            input=json.dumps({"sha": expected_head, "merge_method": "squash"}),
        )
        if not isinstance(data, dict) or data.get("merged") is not True:
            raise GitHubError("GitHub did not squash merge the pull request")

    def merge_commit(self, number: int, expected_head: str) -> None:
        if not expected_head:
            raise GitHubError("an expected pull request head is required for merge")
        path = f"{self._api_repository()}/pulls/{number}/merge"
        data = self._json(
            "api",
            path,
            "--method",
            "PUT",
            "--input",
            "-",
            input=json.dumps({"sha": expected_head, "merge_method": "merge"}),
        )
        if not isinstance(data, dict) or data.get("merged") is not True:
            raise GitHubError("GitHub did not merge the pull request")

    def merge_commit_sha(self, number: int) -> str:
        data = self._json(
            "pr", "view", str(number), "--json", "state,mergeCommit", *self._repository_flags()
        )
        commit = (
            data.get("mergeCommit")
            if isinstance(data, dict) and data.get("state") == "MERGED"
            else None
        )
        sha = commit.get("oid") if isinstance(commit, dict) else None
        if not isinstance(sha, str) or not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", sha):
            raise GitHubError(f"pull request {number} has no merge commit")
        return sha

    def pull_request_state(self, number: int) -> tuple[str, str]:
        data = self._json(
            "pr", "view", str(number), "--json", "state,headRefOid", *self._repository_flags()
        )
        state = data.get("state") if isinstance(data, dict) else None
        sha = data.get("headRefOid") if isinstance(data, dict) else None
        if not isinstance(state, str) or not state or not isinstance(sha, str) or not sha:
            raise GitHubError("gh pr view returned an unexpected shape")
        return state, sha

    def head_sha(self, number: int) -> str:
        data = self._json(
            "pr", "view", str(number), "--json", "headRefOid", *self._repository_flags()
        )
        sha = data.get("headRefOid") if isinstance(data, dict) else None
        if not isinstance(sha, str) or not sha:
            raise GitHubError("gh pr view returned an unexpected shape")
        return sha

    def checks(self, number: int) -> tuple[GitHubCheck, ...]:
        try:
            data = self._json(
                "pr",
                "checks",
                str(number),
                "--json",
                "name,state,bucket",
                *self._repository_flags(),
            )
        except ToolError as error:
            if "no checks reported" in error.stderr:
                return ()
            raise
        if not isinstance(data, list):
            raise GitHubError("gh pr checks returned an unexpected shape")
        checks: list[GitHubCheck] = []
        for item in data:
            if not isinstance(item, dict):
                raise GitHubError("gh pr checks returned an unexpected shape")
            name = item.get("name")
            bucket = item.get("bucket")
            if not isinstance(name, str) or not isinstance(bucket, str):
                raise GitHubError("gh pr checks returned an unexpected shape")
            if bucket not in _BUCKET_STATES:
                raise GitHubError(f"gh pr checks returned unknown bucket: {bucket}")
            status, conclusion = _BUCKET_STATES[bucket]
            checks.append(GitHubCheck(name, status, conclusion))
        return tuple(checks)

    def workflow_runs(self, workflow: str, commit: str) -> tuple[GitHubRun, ...]:
        data = self._json(
            "run",
            "list",
            "--workflow",
            workflow,
            "--commit",
            commit,
            "--limit",
            str(_LIST_LIMIT),
            "--json",
            "databaseId,status,conclusion",
            *self._repository_flags(),
        )
        return self._runs(data, len_limit=True)

    def branch_runs(self, workflow: str, branch: str) -> tuple[GitHubRun, ...]:
        data = self._json(
            "run",
            "list",
            "--workflow",
            workflow,
            "--branch",
            branch,
            "--limit",
            str(_LIST_LIMIT),
            "--json",
            "databaseId,status,conclusion,url",
            *self._repository_flags(),
        )
        return self._runs(data, len_limit=False)

    def _runs(self, data: JsonValue, *, len_limit: bool) -> tuple[GitHubRun, ...]:
        if not isinstance(data, list):
            raise GitHubError("gh run list returned an unexpected shape")
        if len_limit and len(data) >= _LIST_LIMIT:
            raise GitHubError(f"gh run list reached its limit of {_LIST_LIMIT} runs")
        runs: list[GitHubRun] = []
        for item in data:
            number = item.get("databaseId") if isinstance(item, dict) else None
            status = item.get("status") if isinstance(item, dict) else None
            conclusion = item.get("conclusion") if isinstance(item, dict) else None
            url = item.get("url") if isinstance(item, dict) else None
            if (
                isinstance(number, bool)
                or not isinstance(number, int)
                or not isinstance(status, str)
                or (conclusion is not None and not isinstance(conclusion, str))
                or (url is not None and not isinstance(url, str))
            ):
                raise GitHubError("gh run list returned an unexpected shape")
            runs.append(GitHubRun(number, status, conclusion or None, url or ""))
        return tuple(runs)

    def dispatch_workflow(
        self, workflow: str, ref: str, inputs: Mapping[str, str] | None = None
    ) -> None:
        args = ["workflow", "run", workflow, "--ref", ref]
        for key, value in sorted((inputs or {}).items()):
            args.extend(["-f", f"{key}={value}"])
        args.extend(self._repository_flags())
        self._text(*args)

    def cancel_run(self, run_number: int) -> None:
        self._text("run", "cancel", str(run_number), *self._repository_flags())

    def run_jobs(self, run_number: int) -> tuple[GitHubJob, ...]:
        repository = self._repository or "{owner}/{repo}"
        data = self._json(
            "api",
            f"repos/{repository}/actions/runs/{run_number}/jobs?per_page={_LIST_LIMIT}",
        )
        total = data.get("total_count") if isinstance(data, dict) else None
        items = data.get("jobs") if isinstance(data, dict) else None
        if not isinstance(total, int) or not isinstance(items, list):
            raise GitHubError("gh api returned an unexpected job list")
        if total != len(items):
            raise GitHubError(f"gh api returned {len(items)} of {total} jobs")
        jobs: list[GitHubJob] = []
        for item in items:
            name = item.get("name") if isinstance(item, dict) else None
            status = item.get("status") if isinstance(item, dict) else None
            conclusion = item.get("conclusion") if isinstance(item, dict) else None
            if (
                not isinstance(name, str)
                or not isinstance(status, str)
                or (conclusion is not None and not isinstance(conclusion, str))
            ):
                raise GitHubError("gh api returned an unexpected job list")
            jobs.append(GitHubJob(name, status, conclusion or None))
        return tuple(jobs)

    def latest_successful_run(self, workflow: str, branch: str) -> int | None:
        data = self._json(
            "run",
            "list",
            "--workflow",
            workflow,
            "--branch",
            branch,
            "--status",
            "success",
            "--limit",
            "1",
            "--json",
            "databaseId",
            *self._repository_flags(),
        )
        if not isinstance(data, list) or len(data) > 1:
            raise GitHubError("gh run list returned an unexpected shape")
        if not data:
            return None
        item = data[0]
        number = item.get("databaseId") if isinstance(item, dict) else None
        if isinstance(number, bool) or not isinstance(number, int):
            raise GitHubError("gh run list returned an unexpected shape")
        return number

    def run_artifacts(self, run_number: int) -> tuple[GitHubArtifact, ...]:
        repository = self._repository or "{owner}/{repo}"
        data = self._json(
            "api", f"repos/{repository}/actions/runs/{run_number}/artifacts?per_page={_LIST_LIMIT}"
        )
        total = data.get("total_count") if isinstance(data, dict) else None
        items = data.get("artifacts") if isinstance(data, dict) else None
        if not isinstance(total, int) or not isinstance(items, list):
            raise GitHubError("gh api returned an unexpected artifact list")
        if total != len(items):
            raise GitHubError(f"gh api returned {len(items)} of {total} artifacts")
        artifacts: list[GitHubArtifact] = []
        for item in items:
            name = item.get("name") if isinstance(item, dict) else None
            expired = item.get("expired") if isinstance(item, dict) else None
            if not isinstance(name, str) or not isinstance(expired, bool):
                raise GitHubError("gh api returned an unexpected artifact list")
            artifacts.append(GitHubArtifact(name, expired))
        return tuple(artifacts)

    def download_artifact(self, run_number: int, name: str, directory: Path) -> None:
        self._text(
            "run",
            "download",
            str(run_number),
            "--name",
            name,
            "--dir",
            str(directory),
            *self._repository_flags(),
        )
