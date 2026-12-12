"""latest_successful_run is absent on the base tree, so these tests error there."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from orchestra.tools import JsonValue
from orchestra.tools.github import GitHubError, GitHubGh
from orchestra.tools.testing import ScriptedRun, scripted

RUN_ARGV = (
    "gh",
    "run",
    "list",
    "--workflow",
    "scheduled.yml",
    "--branch",
    "main",
    "--status",
    "success",
    "--limit",
    "1",
    "--json",
    "databaseId",
)


def _runs(output: JsonValue) -> ScriptedRun:
    return scripted(GitHubGh, {RUN_ARGV: json.dumps(output)})


def test_latest_successful_run_returns_the_only_id(tmp_path: Path) -> None:
    found = GitHubGh(tmp_path, run=_runs([{"databaseId": 42}])).latest_successful_run(
        "scheduled.yml", "main"
    )
    assert found == 42


def test_latest_successful_run_returns_none_when_the_list_is_empty(tmp_path: Path) -> None:
    found = GitHubGh(tmp_path, run=_runs([])).latest_successful_run("scheduled.yml", "main")
    assert found is None


@pytest.mark.parametrize(
    "output",
    [{}, [{}, {}], [True], [{"databaseId": True}], [{"databaseId": "42"}], ["row"]],
)
def test_latest_successful_run_rejects_a_wrong_shape(tmp_path: Path, output: JsonValue) -> None:
    with pytest.raises(GitHubError, match="unexpected shape"):
        GitHubGh(tmp_path, run=_runs(output)).latest_successful_run("scheduled.yml", "main")
