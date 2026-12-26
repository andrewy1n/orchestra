import ast
import importlib
import json
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

import orchestra.conductor
from orchestra.tools import JsonValue
from orchestra.tools.github import GitHubError, GitHubGh, GitHubPullRequest, conclusion_passes
from orchestra.tools.testing import ScriptedRun, scripted


@pytest.mark.parametrize(
    ("conclusion", "passes"),
    [
        ("success", True),
        ("neutral", True),
        ("skipped", True),
        ("failure", False),
        ("cancelled", False),
        (None, False),
    ],
)
def test_conclusion_passes(conclusion: str | None, passes: bool) -> None:
    assert conclusion_passes(conclusion) is passes


def test_comment_api_reads_all_pages_and_uses_configured_repository(tmp_path: Path) -> None:
    root = "repos/o/r"
    responses = {
        ("gh", "api", "user"): '{"login":"Reviewer"}',
        ("gh", "api", f"{root}/pulls/7"): '{"body":"Description\\n"}',
        ("gh", "api", f"{root}/pulls/7/comments", "--paginate", "--slurp"): (
            '[[{"id":1}],[{"id":2}]]'
        ),
        ("gh", "api", f"{root}/issues/7/comments", "--paginate", "--slurp"): "[[]]",
        ("gh", "api", f"{root}/pulls/7/reviews", "--paginate", "--slurp"): '[[{"id":3}]]',
    }
    run = scripted(GitHubGh, responses)
    client = GitHubGh(tmp_path, adapter_config={"repository": "o/r"}, run=run)

    assert client.account_login() == "Reviewer"
    assert client.pull_request_body(7) == "Description\n"
    assert client.list_review_comments(7) == ({"id": 1}, {"id": 2})
    assert client.list_conversation_comments(7) == ()
    assert client.list_reviews(7) == ({"id": 3},)


def test_comment_api_writes_bodies_on_stdin(tmp_path: Path) -> None:
    root = "repos/{owner}/{repo}"
    commands = (
        ("gh", "api", f"{root}/pulls/7/comments/12/replies", "--method", "POST", "--input", "-"),
        ("gh", "api", f"{root}/issues/7/comments", "--method", "POST", "--input", "-"),
        ("gh", "api", f"{root}/pulls/7", "--method", "PATCH", "--input", "-"),
    )
    run = Mock(side_effect=scripted(GitHubGh, dict.fromkeys(commands, "{}")))
    client = GitHubGh(tmp_path, run=run)
    body = 'Reply with "quotes"\nand a new line'

    client.reply_to_review_comment(7, 12, body)
    client.post_conversation_comment(7, body)
    client.update_pull_request_body(7, body)

    for call, command in zip(run.call_args_list[1:], commands, strict=True):
        assert tuple(call.args[0]) == command
        assert json.loads(call.kwargs["input"]) == {"body": body}


def test_comment_api_rejects_unexpected_payloads(tmp_path: Path) -> None:
    root = "repos/{owner}/{repo}"
    pages = ("gh", "api", f"{root}/pulls/7/comments", "--paginate", "--slurp")
    user = ("gh", "api", "user")
    pull = ("gh", "api", f"{root}/pulls/7")
    cases = (
        (user, "{}", "no login", "login"),
        (pages, "{}", "unexpected", "pages"),
        (pages, "[1]", "unexpected", "page"),
        (pages, "[[1]]", "unexpected", "row"),
        (pull, "[]", "unexpected", "body"),
        (pull, '{"body":1}', "unexpected", "body"),
    )
    for command, payload, message, kind in cases:
        client = GitHubGh(tmp_path, run=scripted(GitHubGh, {command: payload}))
        with pytest.raises(GitHubError, match=message):
            if kind == "login":
                client.account_login()
            elif kind == "body":
                client.pull_request_body(7)
            else:
                client.list_review_comments(7)
    client = GitHubGh(tmp_path, run=scripted(GitHubGh, {pull: '{"body":null}'}))
    assert client.pull_request_body(7) == ""


def _conductor_modules_defining(class_name: str) -> list[str]:
    root = Path(orchestra.conductor.__file__).parent
    found: list[str] = []
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text())
        if any(
            isinstance(node, ast.ClassDef) and node.name == class_name for node in ast.walk(tree)
        ):
            found.append(path.name)
    return found


def test_no_conductor_module_defines_github_gh() -> None:
    assert _conductor_modules_defining("GitHubGh") == []


def test_github_gh_lives_in_tools() -> None:
    module = importlib.import_module("orchestra.tools.github")
    assert module.GitHubGh.__module__ == "orchestra.tools.github"


LIST_ARGV = (
    "gh",
    "pr",
    "list",
    "--state",
    "all",
    "--limit",
    "200",
    "--json",
    "number,state,isDraft,mergedAt,url,headRefName,headRefOid,isCrossRepository,title,additions,deletions",
)
ROW: dict[str, JsonValue] = {
    "number": 7,
    "state": "MERGED",
    "isDraft": False,
    "mergedAt": "2026-01-02T03:04:05Z",
    "url": "https://github.com/o/r/pull/7",
    "headRefName": "phase/p1",
    "headRefOid": "abc",
    "isCrossRepository": False,
    "title": "feat: add filters",
    "additions": 120,
    "deletions": 14,
}


def _listing(output: JsonValue, *flags: str) -> ScriptedRun:
    return scripted(GitHubGh, {(*LIST_ARGV, *flags): json.dumps(output)})


def test_list_pull_requests_reads_one_call_and_drops_other_repositories(tmp_path: Path) -> None:
    open_row = {**ROW, "number": 8, "state": "OPEN", "isDraft": True, "mergedAt": None}
    fork = {**ROW, "number": 9, "isCrossRepository": True}
    run = _listing([ROW, open_row, fork])

    found = GitHubGh(tmp_path, run=run).list_pull_requests()

    merged_at = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    url = "https://github.com/o/r/pull/7"
    assert found == (
        GitHubPullRequest(
            7, url, "MERGED", False, merged_at, "phase/p1", "abc", "feat: add filters", 120, 14
        ),
        GitHubPullRequest(
            8, url, "OPEN", True, None, "phase/p1", "abc", "feat: add filters", 120, 14
        ),
    )
    assert [call[1:3] for call in run.calls] == [("--version",), ("pr", "list")]


def test_list_pull_requests_passes_the_configured_repository(tmp_path: Path) -> None:
    run = _listing([], "-R", "o/r")

    client = GitHubGh(tmp_path, adapter_config={"repository": "o/r"}, run=run)

    assert client.list_pull_requests() == ()


@pytest.mark.parametrize(
    "output",
    [
        {},
        ["row"],
        [{**ROW, "number": True}],
        [{**ROW, "state": "LOCKED"}],
        [{**ROW, "isDraft": None}],
        [{**ROW, "mergedAt": "yesterday"}],
        [{**ROW, "mergedAt": 5}],
        [{key: value for key, value in ROW.items() if key != "mergedAt"}],
        [{**ROW, "isCrossRepository": "no"}],
        [{**ROW, "headRefName": None}],
    ],
)
def test_list_pull_requests_rejects_a_wrong_shape(tmp_path: Path, output: JsonValue) -> None:
    with pytest.raises(GitHubError, match="unexpected shape"):
        GitHubGh(tmp_path, run=_listing(output)).list_pull_requests()
