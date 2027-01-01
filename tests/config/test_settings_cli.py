"""CLI grammar, JSON results and exit codes for `orchestra settings`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from orchestra.cli import main
from orchestra.tools.git import Git

BASE = '[verify.unit]\nrunner = ["pytest", "{tests}", "--junitxml={report}"]\n'


def _repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    Git(root).text("init", "-q")
    Git(root).text("config", "user.email", "test@example.com")
    Git(root).text("config", "user.name", "test")
    (root / "orchestra.toml").write_text(
        BASE + "\n[deliver]\njob_timeout_s = 11\n", encoding="utf-8"
    )
    Git(root).text("add", "orchestra.toml")
    Git(root).text("commit", "-qm", "config")
    return root


def test_settings_commands_print_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = _repo(tmp_path)
    code = main(["settings", "describe", "--cwd", str(root)])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    described = json.loads(captured.out)
    assert described["worktree"] == str(root)
    assert any(item["key"] == "deliver.job_timeout_s" for item in described["settings"])
    code = main(["settings", "preview", "--cwd", str(root), "deliver.job_timeout_s=15"])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    previewed = json.loads(captured.out)
    assert previewed["valid"] is True
    assert previewed["scope"] == "project"
    code = main(
        [
            "settings",
            "apply",
            "--cwd",
            str(root),
            "--expected-revision",
            previewed["expected_revision"],
            "deliver.job_timeout_s=15",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0, captured.err
    applied = json.loads(captured.out)
    assert applied["revision"].startswith("sha256:")
    code = main(
        [
            "settings",
            "reset",
            "--cwd",
            str(root),
            "--expected-revision",
            applied["revision"],
            "deliver.job_timeout_s",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0, captured.err
    code = main(
        [
            "settings",
            "validate",
            "--cwd",
            str(root),
            "--scope",
            "global",
            "deliver.fix_retries=1",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0, captured.err


def test_invalid_settings_input_exits_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = _repo(tmp_path)
    code = main(["settings", "preview", "--cwd", str(root), 'review.rules="x"'])
    captured = capsys.readouterr()
    assert code == 2
    assert "orchestra settings preview:" in captured.err
    assert "review.rules" in captured.err
    code = main(
        [
            "settings",
            "apply",
            "--cwd",
            str(root),
            "--expected-revision",
            "absent",
            "deliver.job_timeout_s=12",
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "stale" in captured.err


def test_settings_revision_and_invalid_literal_name_key(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _repo(tmp_path)
    original = (root / "orchestra.toml").read_text(encoding="utf-8")
    (root / "orchestra.toml").write_text(original + "# local edit\n", encoding="utf-8")
    code = main(
        [
            "settings",
            "preview",
            "--cwd",
            str(root),
            "--revision",
            "HEAD",
            "deliver.job_timeout_s=15",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0, captured.err
    previewed = json.loads(captured.out)
    assert previewed["changes"][0]["before"] == 11
    assert previewed["changes"][0]["value"] == 15
    code = main(
        [
            "settings",
            "apply",
            "--cwd",
            str(root),
            "--revision",
            "HEAD",
            "--expected-revision",
            previewed["expected_revision"],
            "deliver.job_timeout_s=15",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0, captured.err
    text = (root / "orchestra.toml").read_text(encoding="utf-8")
    assert "# local edit" in text
    assert "job_timeout_s = 15" in text
    code = main(
        [
            "settings",
            "preview",
            "--cwd",
            str(root),
            "deliver.job_timeout_s=not-a-literal",
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "orchestra settings preview:" in captured.err
    assert "deliver.job_timeout_s" in captured.err
