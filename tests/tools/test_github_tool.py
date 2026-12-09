import ast
import importlib
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

import orchestra.conductor
from orchestra.tools import JsonValue
from orchestra.tools.github import GitHubError, GitHubGh, GitHubPullRequest
from orchestra.tools.testing import ScriptedRun, scripted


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
    "number,state,isDraft,mergedAt,url,headRefName,headRefOid,isCrossRepository",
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
}


def _listing(output: JsonValue, *flags: str) -> ScriptedRun:
    return scripted(GitHubGh, {(*LIST_ARGV, *flags): json.dumps(output)})


def test_list_pull_requests_reads_one_call_and_drops_other_repositories(tmp_path: Path) -> None:
    open_row = {**ROW, "number": 8, "state": "OPEN", "isDraft": True, "mergedAt": None}
    fork = {**ROW, "number": 9, "isCrossRepository": True}
    run = _listing([ROW, open_row, fork])

    found = GitHubGh(tmp_path, run=run).list_pull_requests()

    merged_at = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    url = "https://github.com/o/r/pull/7"
    assert found == (
        GitHubPullRequest(7, url, "MERGED", False, merged_at, "phase/p1", "abc"),
        GitHubPullRequest(8, url, "OPEN", True, None, "phase/p1", "abc"),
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
