from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

import orchestra.cli as cli
from orchestra.conductor.landing import land
from orchestra.config.project_config import DEFAULT_RUNNER, load_project_config_at_revision
from orchestra.tools.github import GitHubCheck
from orchestra.tuner.plugins import api as plugins


def _git(root: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def _init_repo(root: Path, branch: str = "main") -> None:
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "-q", "-b", branch)
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "test")


def _config_text(
    runner: tuple[str, ...] = DEFAULT_RUNNER,
    *,
    landing: bool = False,
) -> str:
    text = f"[verify.unit]\nrunner = {json.dumps(runner)}\n"
    if landing:
        text += '\n[land]\nadapter = "github-pr"\nmerge = "human"\n'
    return text


def _commit_config(root: Path, text: str, message: str) -> str:
    (root / "orchestra.toml").write_text(text, encoding="utf-8")
    _git(root, "add", "orchestra.toml")
    _git(root, "commit", "-qm", message)
    return _git(root, "rev-parse", "HEAD")


def test_missing_config_fails_clearly(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    result = cli.main(
        ["levels", "run", "--trigger", "task-close", "--revision", "r", "--cwd", str(tmp_path)]
    )

    assert result == 2
    assert "required project config is missing" in capsys.readouterr().err


def test_commit_pinned_runner_uses_the_target_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init_repo(tmp_path)
    runner_at_target = ("python3", "-m", "pytest", "--target", "{tests}", "--junitxml={report}")
    target = _commit_config(tmp_path, _config_text(runner_at_target), "target config")
    _commit_config(
        tmp_path,
        _config_text(("pytest", "--later", "{tests}", "--junitxml={report}")),
        "later config",
    )
    _git(tmp_path, "checkout", "-q", target)
    (tmp_path / "orchestra.toml").write_text(
        _config_text(("pytest", "--dirty", "{tests}", "--junitxml={report}")),
        encoding="utf-8",
    )
    captured: list[tuple[str, ...]] = []

    def run_tests(root: Path, tests: tuple[str, ...], runner: tuple[str, ...]) -> dict[str, str]:
        assert root == tmp_path
        assert tests == ("tests/test_widget.py::test_widget",)
        captured.append(runner)
        return {tests[0]: "passed"}

    monkeypatch.setattr(plugins, "run_tests", run_tests)
    config = load_project_config_at_revision(tmp_path, target)
    plugins.UnitPlugin().run(
        config,
        plugins.PluginContext(
            root=tmp_path,
            stage="task",
            revision=target,
            tests=("tests/test_widget.py::test_widget",),
            kind="deliver",
            domain="general",
        ),
    )

    assert config.runner == runner_at_target
    assert captured == [runner_at_target]


def test_exact_argv_reaches_the_configured_process(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    capture_file = tmp_path / "argv.json"
    code = (
        "import json,pathlib,sys;"
        "argv=sys.argv[2:];"
        "pathlib.Path(sys.argv[1]).write_text(json.dumps(argv));"
        "report=next(arg.split('=',1)[1] for arg in argv if arg.startswith('--junitxml='));"
        'pathlib.Path(report).write_text(\'<testsuite><testcase file="tests/test_widget.py" '
        'classname="tests.test_widget" name="test_widget" /></testsuite>\')'
    )
    runner = (
        sys.executable,
        "-c",
        code,
        str(capture_file),
        "value with spaces",
        "{tests}",
        "--junitxml={report}",
    )
    revision = _commit_config(tmp_path, _config_text(runner), "argv config")

    result = plugins.UnitPlugin().run(
        load_project_config_at_revision(tmp_path, revision),
        plugins.PluginContext(
            root=tmp_path,
            stage="task",
            revision=revision,
            tests=("tests/test_widget.py::test_widget",),
            kind="deliver",
            domain="general",
        ),
    )

    captured = json.loads(capture_file.read_text(encoding="utf-8"))
    assert captured[:2] == ["value with spaces", "tests/test_widget.py::test_widget"]
    assert len(captured) == 3
    assert captured[2].startswith("--junitxml=")
    assert result.verdict == "pass"


def test_builtins_only_are_registered() -> None:
    assert plugins.registered_plugin_ids() == (
        "meta-base-replay",
        "meta-diff-coverage",
        "meta-sensitivity",
        "meta-test-churn",
        "meta-trust-surface",
        "review",
        "test-impacted",
        "unit",
    )


def test_github_lifecycle_uses_packet_waits_and_reports_without_merge(tmp_path: Path) -> None:
    _init_repo(tmp_path, branch="phase/project-config")
    revision = _commit_config(tmp_path, _config_text(landing=True), "landing config")
    packet_body = "## Summary\nOpen the final phase proof.\n\n## Verified (Block)\nproof id\n\n## Surface (Human Eyes)\nnone\n\n## Advisory\nnone\n\n## Diff\n1 file changed\n"
    description = {
        "problem": "Project config policy is required.",
        "approach": "Use a configured adapter.",
        "exit_criteria": "The adapter reports completed CI.",
    }

    class FakeGitHub:
        def __init__(self) -> None:
            self.events: list[str] = []
            self.body = ""
            self.poll = 0
            self.head = ""

        def head_sha(self, number: int) -> str:
            return self.head

        def push_branch(self, remote: str, branch: str) -> None:
            self.events.append(f"push:{remote}:{branch}")

        def find_pull_request(self, head: str) -> tuple[int, str] | None:
            return None

        def update_pull_request(self, number: int, title: str, body: str) -> None:
            self.events.append(f"update:{number}:{title}")

        def pull_request_is_draft(self, number: int) -> bool:
            return False

        def set_pull_request_draft(self, number: int, *, draft: bool) -> None:
            self.events.append(f"draft:{number}:{draft}")

        def create_pull_request(
            self, head: str, base: str, title: str, body: str, *, draft: bool = False
        ) -> tuple[int, str]:
            self.events.append(f"create:{head}:{base}:{title}")
            self.body = body
            return 42, "https://github.com/owner/repo/pull/42"

        def checks(self, number: int) -> tuple[GitHubCheck, ...]:
            self.poll += 1
            return (
                (GitHubCheck("CI", "in_progress", None),)
                if self.poll == 1
                else (GitHubCheck("CI", "completed", "success"),)
            )

    github = FakeGitHub()
    github.head = revision

    result = land.dispatch_land(
        tmp_path,
        packet_body,
        poll_interval_s=0.001,
        timeout_s=10,
        title="Project config (project-config)",
        description=description,
        client=github,
        base="main",
    )

    assert result.result == "success"
    assert (result.number, result.url) == (42, "https://github.com/owner/repo/pull/42")
    assert github.body.startswith("## What this PR is for\n\nProject config policy is required.\n")
    assert "\n## Approach\n\nUse a configured adapter.\n" in github.body
    assert "\n## Exit criteria\n\nThe adapter reports completed CI.\n" in github.body
    assert "## Proof packet" in github.body
    assert "### Summary\nOpen the final phase proof." in github.body
    assert "### Verified (Block)\nproof id" in github.body
    assert "### Surface (Human Eyes)\nnone" in github.body
    assert "### Diff" not in github.body
    assert "1 file changed" not in github.body
    assert github.poll == 2
    assert all("merge" not in event for event in github.events)
