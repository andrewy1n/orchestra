from __future__ import annotations

import fnmatch
import re
from pathlib import Path

import pytest
import yaml

from orchestra.conductor.verification.runners.github_actions import (
    BRANCH_PREFIX,
    plan_remote_jobs,
)
from orchestra.tuner.plugins.work import TestGroup, TestWork

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
REMOTE = WORKFLOWS / "remote-checks.yml"


def _mapping(value: object) -> dict[str, object]:
    assert isinstance(value, dict)
    result: dict[str, object] = {}
    for key, item in value.items():
        if key is True:
            result["on"] = item
        elif isinstance(key, str):
            result[key] = item
    return result


def _load(path: Path) -> dict[str, object]:
    data: object = yaml.safe_load(path.read_text(encoding="utf-8"))
    return _mapping(data)


def _triggers(data: dict[str, object]) -> dict[str, object]:
    raw: object = data.get("on", {})
    if isinstance(raw, str):
        return {raw: None}
    return _mapping(raw)


def _work() -> tuple[TestWork, dict[str, float]]:
    groups = (
        TestGroup(
            ("tests/a/test_one.py", "tests/a/test_two.py"),
            (
                "python",
                "-m",
                "pytest",
                "-n",
                "auto",
                "--confcutdir=tests/a",
                "tests/a/test_one.py",
                "tests/a/test_two.py",
                "--junitxml={report}",
            ),
        ),
        TestGroup(
            ("tests/b/test_three.py",),
            (
                "python",
                "-m",
                "pytest",
                "-n",
                "auto",
                "--confcutdir=tests/b",
                "tests/b/test_three.py",
                "--junitxml={report}",
            ),
        ),
        TestGroup(
            ("tests/c/test_four.py", "tests/c/test_five.py"),
            (
                "python",
                "-m",
                "pytest",
                "-n",
                "auto",
                "--confcutdir=tests/c",
                "tests/c/test_four.py",
                "tests/c/test_five.py",
                "--junitxml={report}",
            ),
        ),
    )
    files = tuple(path for group in groups for path in group.files)
    seconds = {
        "tests/a/test_one.py": 60.0,
        "tests/a/test_two.py": 20.0,
        "tests/b/test_three.py": 50.0,
        "tests/c/test_four.py": 40.0,
        "tests/c/test_five.py": 30.0,
    }
    return TestWork(files=files, groups=groups), seconds


def test_split_runs_each_file_once_with_its_group_options_and_balances_time() -> None:
    work, seconds = _work()
    jobs = plan_remote_jobs(work, seconds, workers=2, max_groups=8)

    assert len(jobs) == 2
    seen: list[str] = []
    totals: list[float] = []
    for job in jobs:
        total = 0.0
        for part in job:
            assert part.files
            assert part.argv.count("--junitxml={report}") == 1
            assert "-n" in part.argv and "auto" in part.argv
            groups = [group for group in work.groups if set(part.files) <= set(group.files)]
            assert len(groups) == 1
            group = groups[0]
            cutdir = next(token for token in group.argv if token.startswith("--confcutdir="))
            assert cutdir in part.argv
            assert all(path in part.argv for path in part.files)
            assert not any(
                path in part.argv
                for other in work.groups
                if other is not group
                for path in other.files
            )
            seen.extend(part.files)
            total += sum(seconds[path] for path in part.files)
        totals.append(total)
    assert sorted(seen) == sorted(work.files)
    assert len(seen) == len(set(seen))
    assert max(totals) - min(totals) <= max(seconds.values()) / 2


def test_small_selections_use_fewer_groups_and_max_groups_caps_the_split() -> None:
    groups = tuple(
        TestGroup((f"test_{index}.py",), ("pytest", f"test_{index}.py", "--junitxml={report}"))
        for index in range(10)
    )
    work = TestWork(files=tuple(group.files[0] for group in groups), groups=groups)
    small = {path: 1.0 for path in work.files}
    assert len(plan_remote_jobs(work, small, workers=4, max_groups=8)) == 1

    large = {path: 60.0 for path in work.files}
    jobs = plan_remote_jobs(work, large, workers=1, max_groups=3)
    assert len(jobs) == 3
    assert len(plan_remote_jobs(work, large, workers=1, max_groups=8)) == 8


def _job(data: dict[str, object]) -> dict[str, object]:
    jobs = _mapping(data["jobs"])
    assert len(jobs) == 1
    return _mapping(next(iter(jobs.values())))


def _steps(job: dict[str, object]) -> list[dict[str, object]]:
    raw = job["steps"]
    assert isinstance(raw, list)
    result: list[dict[str, object]] = []
    for item in raw:
        result.append(_mapping(item))
    return result


def test_workflow_has_the_required_setup_history_token_and_no_secrets_or_cache() -> None:
    data = _load(REMOTE)
    text = REMOTE.read_text(encoding="utf-8")
    job = _job(data)
    steps = _steps(job)

    assert set(_triggers(data)) == {"workflow_dispatch"}
    assert data["permissions"] == {"contents": "read"}
    assert job.get("permissions", {"contents": "read"}) == {"contents": "read"}
    assert "secrets." not in text
    assert "actions/cache" not in text
    assert "continue-on-error" not in text
    assert "failure()" not in text
    strategy = _mapping(job["strategy"])
    assert strategy["fail-fast"] is False
    matrix = _mapping(strategy["matrix"])
    assert "fromJSON(inputs.groups)" in str(matrix["group"])

    for step in steps:
        uses = step.get("uses")
        options = _mapping(step.get("with", {}))
        if isinstance(uses, str):
            match = re.fullmatch(r"([^@]+)@([0-9a-f]{40})", uses)
            assert match is not None, uses
        if isinstance(uses, str) and uses.startswith("astral-sh/setup-uv@"):
            assert options["python-version"] == "3.11"
            assert options["enable-cache"] is False
        if isinstance(uses, str) and uses.startswith("actions/setup-node@"):
            assert "cache" not in options
        if isinstance(uses, str) and uses.startswith("actions/setup-go@"):
            assert options["cache"] is False
        if isinstance(uses, str) and uses.startswith("actions/checkout@"):
            assert options["fetch-depth"] == 0

    runs = [str(step["run"]) for step in steps if isinstance(step.get("run"), str)]
    assert any("uv sync --locked --group dev" in run for run in runs)
    assert any("HEAD^" in run for run in runs)
    assert all("${{" not in run for run in runs)

    prepare = next(step for step in steps if step.get("id") == "prepare")
    assert _mapping(prepare["env"])["GROUP"] == "${{ matrix.group }}"
    prepare_run = str(prepare["run"])
    assert "continue_after_failure" in prepare_run
    assert "needs_node" in prepare_run
    assert "needs_go" in prepare_run
    assert "needs_frontend" in prepare_run

    for step in steps:
        if str(step.get("uses", "")).startswith("actions/setup-node@"):
            assert "needs_node" in str(step.get("if"))
        if str(step.get("uses", "")).startswith("actions/setup-go@"):
            assert "needs_go" in str(step.get("if"))
        if step.get("run") in ("npm ci", "npm run build"):
            assert "needs_frontend" in str(step.get("if"))
            assert step.get("working-directory") == "dashboard/frontend"

    run_step = next(step for step in steps if step.get("name") == "Run selected tests")
    assert _mapping(run_step["env"])["GROUP"] == "${{ matrix.group }}"
    assert "local_worker" in str(run_step["run"])
    assert "unset CI" in str(run_step["run"])
    upload = next(
        step for step in steps if str(step.get("uses", "")).startswith("actions/upload-artifact@")
    )
    upload_with = _mapping(upload["with"])
    assert "result.json" in str(upload_with["path"])
    assert upload_with["name"] == "result-${{ matrix.group }}"


def test_branch_prefix_does_not_match_any_workflow_trigger_or_name() -> None:
    sample = f"{BRANCH_PREFIX}1790000000-abc"
    for path in sorted(WORKFLOWS.glob("*.yml")):
        assert not sample.startswith(path.name)
        data = _load(path)
        triggers = _triggers(data)
        push = triggers.get("push")
        if isinstance(push, dict):
            branches = push.get("branches", [])
            if isinstance(branches, list):
                assert not any(fnmatch.fnmatch(sample, str(pattern)) for pattern in branches)
        pull = triggers.get("pull_request")
        if isinstance(pull, dict):
            branches = pull.get("branches", [])
            if isinstance(branches, list):
                assert not any(fnmatch.fnmatch(sample, str(pattern)) for pattern in branches)
    assert set(_triggers(_load(REMOTE))) == {"workflow_dispatch"}


@pytest.mark.parametrize("workflow", sorted(WORKFLOWS.glob("*.yml")))
def test_every_workflow_remains_parseable(workflow: Path) -> None:
    assert _load(workflow)
