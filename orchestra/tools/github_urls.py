from __future__ import annotations

import re
from urllib.parse import quote, urlsplit

_PR_PATH = re.compile(r"/([\w.-]+)/([\w.-]+)/pull/([1-9][0-9]*)/?")


def pull_request_coordinates(value: str) -> tuple[str, str, str, str]:
    url = urlsplit(value)
    match = _PR_PATH.fullmatch(url.path)
    host = url.hostname
    if url.scheme != "https" or not host or url.netloc != host or match is None:
        raise ValueError("CI evidence requires a GitHub pull request URL")
    owner, repo, number = match.groups()
    return host, owner, repo, number


_ACTIONS_JOB = re.compile(r"/[\w.-]+/[\w.-]+/actions/runs/([1-9][0-9]*)/job/([1-9][0-9]*)/?")


def actions_job_ids(run_url: str, pull_request_url: str) -> tuple[int, int] | None:
    host, owner, repo, _ = pull_request_coordinates(pull_request_url)
    link = urlsplit(run_url)
    if (
        link.scheme != "https"
        or link.netloc != host
        or not link.path.startswith(f"/{owner}/{repo}/")
    ):
        return None
    match = _ACTIONS_JOB.fullmatch(link.path)
    return (int(match[1]), int(match[2])) if match is not None else None


def branch_rules_endpoint(repository: str, branch: str) -> str:
    return f"{repository}/rules/branches/{quote(branch, safe='')}"
