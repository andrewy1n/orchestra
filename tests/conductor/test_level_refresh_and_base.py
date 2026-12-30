from __future__ import annotations

import os
import shlex
import sys
import tarfile
from pathlib import Path

import pytest
from canon_support import make_project, seed_effort

from orchestra.conductor.verification.check import run_verify_command
from orchestra.conductor.verification.levels import base_run, run_trigger
from orchestra.conductor.verification.levels.records import new_check_run, write_check_runs
from orchestra.conductor.verification.levels.worker import outcome_to_json
from orchestra.config.project_config import ProjectConfig, load_project_config
from orchestra.tools import Git, pinned_code
from orchestra.tuner.evidence.levels import FailureOwner
from orchestra.tuner.plugins.api import PluginContext
from orchestra.tuner.plugins.technique import TechniqueResult
from orchestra.tuner.selection.impacted import ImpactedPlugin


def _configure(root: Path, command: str, *, trigger: str = "task-close", options: str = "") -> None:
    (root / "suite").mkdir(exist_ok=True)
    (root / "orchestra.toml").write_text(
        f"""[verify.unit]
runner = ["pytest", "{{tests}}", "--junitxml={{report}}"]

[checks.tests]
kind = "static"
cwd = "suite"
command = '''{command}'''
{options}
[levels.testing]
trigger = "{trigger}"
budget = 60
checks = ["tests"]
""",
        encoding="utf-8",
    )


def test_blueprint_verify_command_does_not_inherit_the_worker_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(pinned_code.PIN_ENV, str(tmp_path / "pinned"))
    command = f'test -z "${{{pinned_code.PIN_ENV}+set}}"'

    code, _, output, _, _ = run_verify_command(command, cwd=tmp_path, timeout=5)

    assert code == 0, output
    assert os.environ[pinned_code.PIN_ENV] == str(tmp_path / "pinned")


def test_refresh_runs_once_in_check_cwd_after_retries(tmp_path: Path) -> None:
    _configure(
        tmp_path,
        "echo check >> calls; test -f fresh",
        options='retries = 2\nrefresh = "echo refresh >> calls; touch fresh"',
    )
    (outcome,) = run_trigger(tmp_path, "task-close", "HEAD", base="main").outcomes

    assert outcome.status == "pass"
    assert outcome.refreshed
    assert not outcome.flaky
    assert outcome_to_json(outcome)["refreshed"] is True
    assert (tmp_path / "suite" / "calls").read_text().splitlines() == [
        "check",
        "check",
        "check",
        "refresh",
        "check",
    ]


def test_failed_refresh_keeps_the_first_failure(tmp_path: Path) -> None:
    _configure(
        tmp_path,
        "if test -f tried; then echo retry; exit 8; fi; touch tried; echo first; exit 3",
        options='retries = 1\nrefresh = "echo refresh >> calls; exit 9"',
    )
    (outcome,) = run_trigger(tmp_path, "task-close", "HEAD", base="main").outcomes

    assert outcome.status == "fail"
    assert outcome.exit_code == 3
    assert not outcome.refreshed
    assert outcome.owner == "code"
    assert "first" in outcome.output_tail
    assert "retry" not in outcome.output_tail
    assert "echo refresh >> calls; exit 9" in outcome.output_tail
    assert "code 9" in outcome.output_tail
    assert (tmp_path / "suite" / "calls").read_text().splitlines() == ["refresh"]


@pytest.mark.parametrize(
    ("base_tests", "expected", "trigger", "root_relative", "reason"),
    [
        ("assert False", "outside-the-diff", "task-close", False, ""),
        ("assert False", "outside-the-diff", "phase-verify", True, ""),
        ("assert True", "code", "phase-verify", False, "1 of 2 failing tests pass at the merge"),
        (None, "code", "task-close", False, "is not in the merge base"),
        (
            "assert True; __import__('time').sleep(10)",
            "code",
            "phase-verify",
            False,
            "base run timed out after 2s",
        ),
        (
            "raise ValueError('another cause')",
            "code",
            "task-close",
            False,
            "fails at the merge base",
        ),
    ],
)
def test_failed_checks_replay_only_named_nodes_at_merge_base(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    base_tests: str | None,
    expected: str,
    trigger: str,
    root_relative: bool,
    reason: str,
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    git = Git(root)
    git.text("init", "-b", "main")
    git.text("config", "user.email", "test@example.com")
    git.text("config", "user.name", "Test")
    prefix = "suite/" if root_relative else ""
    if root_relative:
        (root / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    _configure(
        root,
        "printf 'rootdir: %s\\n' \"$(cd .. && pwd)\"; "
        f"printf 'FAILED {prefix}test_sample.py::test_replay - assert False\\n"
        f"FAILED {prefix}test_sample.py::test_also_fails - assert False\\n'; exit 1",
        trigger=trigger,
        options="timeout = 2",
    )
    target = root / "suite" / "test_sample.py"
    if base_tests is not None:
        target.write_text(
            f"def test_replay():\n    {base_tests}\n\ndef test_also_fails():\n    assert False\n",
            encoding="utf-8",
        )
    git.text("add", ".")
    git.text("commit", "-m", "merge base")
    merge_base = git.text("rev-parse", "HEAD")
    target.write_text(
        "def test_replay():\n    assert True\n\ndef test_also_fails():\n    assert True\n",
        encoding="utf-8",
    )
    git.text("add", ".")
    git.text("commit", "--allow-empty", "-m", "base tip")
    base = git.text("rev-parse", "HEAD")
    git.text("switch", "--detach", merge_base)
    target.parent.mkdir(exist_ok=True)
    target.write_text(
        "def test_replay():\n    assert False\n\ndef test_also_fails():\n    assert False\n"
        "\ndef test_ignored():\n    assert False\n",
        encoding="utf-8",
    )
    git.text("add", ".")
    git.text("commit", "-m", "head")
    revision = git.text("rev-parse", "HEAD")
    argv_log = tmp_path / "uv-args"
    uv = tmp_path / "uv"
    uv.write_text(
        f"""#!/bin/sh
printf '%s\\n' "$PWD" "$@" > {shlex.quote(str(argv_log))}
test "$1 $2 $3" = 'run --frozen pytest' || exit 2
shift 3
exec {shlex.quote(sys.executable)} -m pytest "$@"
""",
        encoding="utf-8",
    )
    uv.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    before = git.text("worktree", "list", "--porcelain")

    (outcome,) = run_trigger(root, trigger, revision, base=base).outcomes

    assert outcome.status == "fail"
    assert outcome.owner == expected
    assert outcome_to_json(outcome)["owner"] == expected
    if expected == "outside-the-diff":
        assert outcome.replay_revision == merge_base
        assert outcome.failing_node_ids == (
            f"{prefix}test_sample.py::test_replay",
            f"{prefix}test_sample.py::test_also_fails",
        )
    assert git.text("worktree", "list", "--porcelain") == before
    if base_tests is None:
        assert not argv_log.exists()
    else:
        cwd, *args = argv_log.read_text().splitlines()
        assert Path(cwd).name == "suite"
        assert not Path(cwd).exists()
        assert args == [
            "run",
            "--frozen",
            "pytest",
            "test_sample.py::test_replay",
            "test_sample.py::test_also_fails",
        ]
    if reason:
        assert reason in outcome.reason
    else:
        assert not outcome.reason
    if base_tests is not None and "ValueError" in base_tests:
        assert "base: ValueError: another cause; head: assert False" in outcome.reason


def test_base_run_reports_unresolvable_revision(tmp_path: Path) -> None:
    Git(tmp_path).text("init")
    _configure(tmp_path, "printf 'FAILED test_sample.py::test_replay\\n'; exit 1")

    (outcome,) = run_trigger(tmp_path, "task-close", "missing-head", base="missing-base").outcomes

    assert outcome.owner == "code"
    assert "base run failed" in outcome.reason


def test_impacted_plugin_reruns_after_refresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "orchestra.toml").write_text(
        """[verify.unit]
runner = ["pytest", "{tests}", "--junitxml={report}"]

[verify.test-impacted]
base = "main"
source_roots = ["src"]
full_suite = ["full"]
max_map_age_days = 14
batches = [["tests"]]

[checks.full]
kind = "dynamic"
command = "true"

[checks.impacted]
kind = "dynamic"
plugin = "test-impacted"
refresh = "touch fresh"

[levels.testing]
trigger = "task-close"
budget = 60
checks = ["impacted"]
""",
        encoding="utf-8",
    )
    calls: list[bool] = []

    def impacted(
        self: ImpactedPlugin, config: ProjectConfig, context: PluginContext
    ) -> TechniqueResult:
        fresh = (context.root / "fresh").is_file()
        calls.append(fresh)
        return TechniqueResult(
            verdict="pass" if fresh else "error",
            output={"mode": "selected", "files": []},
        )

    monkeypatch.setattr(ImpactedPlugin, "run", impacted)

    (outcome,) = run_trigger(tmp_path, "task-close", "HEAD", base="main").outcomes

    assert calls == [False, True]
    assert outcome.status == "pass"
    assert outcome.refreshed


@pytest.mark.parametrize("owner", ["code", "outside-the-diff"])
def test_refreshed_failure_owner_fits_check_run_schema(tmp_path: Path, owner: FailureOwner) -> None:
    project = make_project(tmp_path)
    seed_effort(project)
    _configure(tmp_path, "false")

    (record,) = write_check_runs(
        project,
        [
            new_check_run(
                phase="p1",
                effort="alpha",
                check=load_project_config(tmp_path).checks["tests"],
                trigger="task-close",
                levels=("testing",),
                revision="head",
                result="fail",
                owner=owner,
                refreshed=True,
            )
        ],
    )

    assert record["payload"]["owner"] == owner
    assert record["payload"]["refreshed"] is True


def test_a_failing_node_outside_the_repository_names_its_path(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    git = Git(root)
    git.text("init", "-b", "main")
    git.text("config", "user.email", "test@example.com")
    git.text("config", "user.name", "Test")
    git.text("commit", "--allow-empty", "-m", "base")
    head = git.text("rev-parse", "HEAD")

    attribution = base_run.classify(
        root, root, root, "main", head, ["../elsewhere/test_x.py::test_a"], {}, 5
    )

    assert attribution.owner == "code"
    assert "outside the repository" in attribution.reason
    assert "test_x.py::test_a" in attribution.reason


def test_export_requires_the_tarfile_data_filter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delattr(tarfile, "data_filter")

    with pytest.raises(pinned_code.PinError, match="data filter"):
        pinned_code.export(tmp_path, tmp_path / "code")
