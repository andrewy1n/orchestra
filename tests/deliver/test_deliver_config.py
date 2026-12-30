from __future__ import annotations

from pathlib import Path

import pytest

from orchestra.config.project_config import DeliverSettings, ProjectConfigError, load_project_config

BASE = '[verify.unit]\nrunner = ["pytest", "{tests}", "--junitxml={report}"]\n'


def _load(tmp_path: Path, section: str) -> DeliverSettings:
    (tmp_path / "orchestra.toml").write_text(BASE + section)
    return load_project_config(tmp_path).deliver


def test_a_config_without_a_deliver_section_uses_the_defaults(tmp_path: Path) -> None:
    assert _load(tmp_path, "") == DeliverSettings("claude-cli", None, 900, 2, 10, "required", ())


def test_the_deliver_section_sets_each_value(tmp_path: Path) -> None:
    section = (
        '[deliver]\nadapter = "claude-cli"\nmodel = "m"\njob_timeout_s = 5\n'
        'fix_retries = 0\npoll_interval_s = 3\nsandbox = "off"\n'
        'sandbox_writable_paths = ["/tmp/extra", "~/.cargo"]\n'
    )
    assert _load(tmp_path, section) == DeliverSettings(
        "claude-cli", "m", 5, 0, 3, "off", ("/tmp/extra", "~/.cargo")
    )


CHECKS = """
[checks.guards]
kind = "static"
command = "true"

[checks.impacted]
kind = "static"
plugin = "test-impacted"

[checks.files]
kind = "static"
command = "lint {files}"
"""


def test_builder_checks_name_command_checks(tmp_path: Path) -> None:
    assert _load(tmp_path, '[deliver]\nbuilder_checks = ["guards"]\n' + CHECKS).builder_checks == (
        "guards",
    )


@pytest.mark.parametrize(
    ("check", "message"),
    [
        ("absent", "deliver.builder_checks lists an unknown check: absent"),
        ("impacted", "deliver.builder_checks lists a check with no command: impacted"),
        ("files", "deliver.builder_checks lists a check with a placeholder command: files"),
    ],
)
def test_a_builder_check_that_a_job_cannot_run_is_a_config_error(
    tmp_path: Path, check: str, message: str
) -> None:
    with pytest.raises(ProjectConfigError, match=message):
        _load(tmp_path, f'[deliver]\nbuilder_checks = ["{check}"]\n' + CHECKS)


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ('models = "m"', "unknown key: models"),
        ('adapter = "nope"', "deliver.adapter: unknown conductor.agent plugin: nope"),
        ('adapter = ""', "deliver.adapter must be a non-empty string"),
        ('model = ""', "deliver.model must be a non-empty string"),
        ("job_timeout_s = 0", "deliver.job_timeout_s must be a positive integer"),
        ("fix_retries = -1", "deliver.fix_retries must be a non-negative integer"),
        ("fix_retries = true", "deliver.fix_retries must be a non-negative integer"),
        ('poll_interval_s = "1"', "deliver.poll_interval_s must be a positive integer"),
        ('sandbox = "maybe"', "deliver.sandbox must be one of required, off"),
        ('sandbox_writable_paths = [""]', "deliver.sandbox_writable_paths must not contain empty"),
        (
            'sandbox_writable_paths = ["relative/cache"]',
            "deliver.sandbox_writable_paths entries must be absolute",
        ),
    ],
)
def test_a_bad_deliver_value_is_a_config_error(tmp_path: Path, line: str, message: str) -> None:
    with pytest.raises(ProjectConfigError, match=message):
        _load(tmp_path, f"[deliver]\n{line}\n")
