"""Shared settings operations, redaction, locking and scoped writes."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from orchestra.config.project_config import ProjectConfigError
from orchestra.config.settings import (
    DescribeResult,
    SettingEntry,
    SettingsStaleError,
    apply,
    describe,
    file_revision,
    preview,
    reset,
    validate,
)
from orchestra.tools.git import Git

BASE = '[verify.unit]\nrunner = ["pytest", "{tests}", "--junitxml={report}"]\n'
COMMENTED = (
    BASE
    + "\n# keep this comment\n[deliver]\njob_timeout_s = 11  # job wait\n"
    + '\n[land]\nadapter = "none"\nconfig = { api_key = "secret-value", region = "eu" }\n'
)


def _repo(tmp_path: Path, text: str = COMMENTED) -> Path:
    root = tmp_path / "repo"
    root.mkdir(parents=True)
    Git(root).text("init", "-q")
    Git(root).text("config", "user.email", "test@example.com")
    Git(root).text("config", "user.name", "test")
    (root / "orchestra.toml").write_text(text, encoding="utf-8")
    Git(root).text("add", "orchestra.toml")
    Git(root).text("commit", "-qm", "config")
    return root


def _entry(result: DescribeResult, key: str) -> SettingEntry:
    return next(item for item in result.settings if item.key == key)


def test_describe_reports_known_settings_and_redacts_nested_secrets(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    (root / "orchestra.local.toml").write_text(
        '[dashboard]\nmerge_users = ["reviewer@example.com"]\n', encoding="utf-8"
    )
    result = describe(root)
    keys = [item.key for item in result.settings]
    assert "deliver.job_timeout_s" in keys
    assert "land.config" in keys
    assert "queue.parallel" in keys
    assert "dashboard.merge_users" in keys
    assert "agents.cooldown_s" in keys
    job = _entry(result, "deliver.job_timeout_s")
    assert job.value == 11
    assert job.allowed_scopes == ("project", "global", "local")
    assert job.activation == "phase-boundary"
    land = _entry(result, "land.config")
    assert land.value == {"api_key": "***", "region": "eu"}
    assert land.redacted is True
    assert "land.config.api_key" in land.redacted_paths
    assert land.writable_scopes == ("project",)
    users = _entry(result, "dashboard.merge_users")
    assert users.value == ["reviewer@example.com"]
    assert users.allowed_scopes == ("local",)
    assert users.writable_scopes == ()
    assert users.origin.layer == "local"
    parallel = _entry(result, "queue.parallel")
    assert parallel.activation == "next-queue-run"


def test_preview_redacts_nested_land_config_and_agents(tmp_path: Path) -> None:
    root = _repo(
        tmp_path,
        COMMENTED
        + """
[agents]
tier_order = ["light"]

[agents.runners.small]
adapter = "claude-cli"
model = "s"
tags = ["python"]

[agents.tiers.light]
pool = ["small"]
policy = "preference"

[agents.sizes]
XS = "light"
S = "light"
M = "light"
L = "light"
XL = "light"

[agents.roles]
repair = "light"
review = "light"
""",
    )
    described = describe(root)
    adapter = _entry(described, "agents.runners.small.adapter")
    assert adapter.value == "claude-cli"
    previewed = preview(
        root,
        "project",
        {"land.config": {"api_key": "secret-value", "region": "us", "nested": {"token": "abc"}}},
    )
    change = next(item for item in previewed.changes if item.key == "land.config")
    assert change.value == {"api_key": "***", "region": "us", "nested": {"token": "***"}}
    assert "land.config.api_key" in change.redacted_paths
    assert "land.config.nested.token" in change.redacted_paths
    assert "secret-value" not in str(change.as_json())
    agent_change = preview(root, "project", {"agents.cooldown_s": 9})
    cooldown = next(item for item in agent_change.changes if item.key == "agents.cooldown_s")
    assert cooldown.value == 9
    assert cooldown.activation == "phase-boundary"


def test_validate_preview_apply_and_reset_preserve_comments(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    original = (root / "orchestra.toml").read_text(encoding="utf-8")
    checked = validate(root, "project", {"deliver.job_timeout_s": 15})
    previewed = preview(root, "project", {"deliver.job_timeout_s": 15})
    assert checked.expected_revision == previewed.expected_revision
    assert (root / "orchestra.toml").read_text(encoding="utf-8") == original
    applied = apply(root, "project", {"deliver.job_timeout_s": 15}, previewed.expected_revision)
    text = (root / "orchestra.toml").read_text(encoding="utf-8")
    assert "# keep this comment" in text
    assert "# job wait" in text
    assert "job_timeout_s = 15" in text
    assert applied.revision == file_revision(root / "orchestra.toml")
    with pytest.raises(SettingsStaleError, match=r"orchestra\.toml"):
        apply(root, "project", {"deliver.job_timeout_s": 16}, previewed.expected_revision)
    reset_preview = preview(root, "project", {})
    reset(root, "project", ["deliver.job_timeout_s"], reset_preview.expected_revision)
    restored = (root / "orchestra.toml").read_text(encoding="utf-8")
    assert "job_timeout_s" not in restored
    assert "# keep this comment" in restored


def test_unknown_and_readonly_keys_write_nothing(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    before = (root / "orchestra.toml").read_bytes()
    with pytest.raises(ProjectConfigError, match="unknown setting"):
        preview(root, "project", {"review.rules": "x"})
    with pytest.raises(ProjectConfigError, match=r"dashboard\.merge_users"):
        apply(root, "local", {"dashboard.merge_users": ["a@example.com"]}, "absent")
    with pytest.raises(ProjectConfigError, match=r"deliver\.sandbox"):
        preview(root, "global", {"deliver.sandbox": "off"})
    assert (root / "orchestra.toml").read_bytes() == before


def test_linked_worktree_writes_the_primary_local_file(tmp_path: Path) -> None:
    root = _repo(tmp_path, BASE + "\n[deliver]\njob_timeout_s = 11\n")
    linked = tmp_path / "linked"
    Git(root).text("worktree", "add", "-q", str(linked), "-b", "phase")
    previewed = preview(linked, "local", {"deliver.job_timeout_s": 19})
    apply(linked, "local", {"deliver.job_timeout_s": 19}, previewed.expected_revision)
    assert (root / "orchestra.local.toml").is_file()
    assert not (linked / "orchestra.local.toml").exists()
    described = describe(linked)
    job = _entry(described, "deliver.job_timeout_s")
    assert job.value == 19
    assert job.origin.layer == "local"


def test_concurrent_apply_lets_one_writer_succeed(tmp_path: Path) -> None:
    root = _repo(tmp_path, BASE + "\n[deliver]\njob_timeout_s = 11\n")
    revision = preview(root, "project", {"deliver.fix_retries": 1}).expected_revision
    start_r, start_w = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(start_w)
        os.read(start_r, 1)
        try:
            apply(root, "project", {"deliver.fix_retries": 3}, revision)
            os._exit(0)
        except SettingsStaleError:
            os._exit(3)
        except Exception:  # noqa: BLE001 -- a child process reports through its exit code
            os._exit(4)
    os.close(start_r)
    os.write(start_w, b"x")
    os.close(start_w)
    try:
        apply(root, "project", {"deliver.fix_retries": 1}, revision)
        parent = "ok"
    except SettingsStaleError:
        parent = "stale"
    _, status = os.waitpid(pid, 0)
    child = os.waitstatus_to_exitcode(status)
    outcomes = {parent, "ok" if child == 0 else "stale" if child == 3 else "error"}
    assert outcomes == {"ok", "stale"}


def test_revision_reads_commit_and_apply_keeps_working_tree_content(tmp_path: Path) -> None:
    committed = BASE + "\n# keep this comment\n[deliver]\njob_timeout_s = 11  # job wait\n"
    root = _repo(tmp_path, committed)
    working = committed.replace("job_timeout_s = 11", "job_timeout_s = 99") + (
        "fix_retries = 4\n# working-tree note\n"
    )
    (root / "orchestra.toml").write_text(working, encoding="utf-8")
    described = describe(root, revision="HEAD")
    assert _entry(described, "deliver.job_timeout_s").value == 11
    previewed = preview(root, "project", {"deliver.job_timeout_s": 15}, revision="HEAD")
    change = previewed.changes[0]
    assert change.before == 11
    assert change.value == 15
    applied = apply(
        root,
        "project",
        {"deliver.job_timeout_s": 15},
        previewed.expected_revision,
        revision="HEAD",
    )
    text = (root / "orchestra.toml").read_text(encoding="utf-8")
    assert "job_timeout_s = 15" in text
    assert "fix_retries = 4" in text
    assert "# working-tree note" in text
    assert applied.revision == file_revision(root / "orchestra.toml")
    reset_preview = preview(root, "project", {}, revision="HEAD")
    reset(
        root,
        "project",
        ["deliver.job_timeout_s"],
        reset_preview.expected_revision,
        revision="HEAD",
    )
    restored = (root / "orchestra.toml").read_text(encoding="utf-8")
    assert "job_timeout_s" not in restored
    assert "fix_retries = 4" in restored
    assert "# working-tree note" in restored


def test_revision_candidates_resolve_written_working_tree(tmp_path: Path) -> None:
    committed = BASE + "\n[deliver]\njob_timeout_s = 11\n"
    root = _repo(tmp_path, committed)
    working = BASE + "\n[deliver]\njob_timeout_s = 99\n\n[land]\nmerge_timeout_s = 4\n"
    (root / "orchestra.toml").write_text(working, encoding="utf-8")
    previewed = preview(root, "project", {}, revision="HEAD")
    applied = reset(
        root,
        "project",
        ["land.merge_timeout_s"],
        previewed.expected_revision,
        revision="HEAD",
    )
    change = applied.changes[0]
    assert change.before == 11
    assert change.value == 99
    assert "merge_timeout_s" not in (root / "orchestra.toml").read_text(encoding="utf-8")


def test_revision_preview_validates_working_tree_candidate(tmp_path: Path) -> None:
    committed = BASE + '\n[deliver]\njob_timeout_s = 11\nadapter = "claude-cli"\nmodel = "s"\n'
    root = _repo(tmp_path, committed)
    working = (
        BASE
        + "\n[deliver]\njob_timeout_s = 11\n"
        + """
[agents]
tier_order = ["light"]

[agents.runners.small]
adapter = "claude-cli"
model = "s"

[agents.tiers.light]
pool = ["small"]
policy = "preference"

[agents.sizes]
XS = "light"
S = "light"
M = "light"
L = "light"
XL = "light"

[agents.roles]
repair = "light"
review = "light"
"""
    )
    (root / "orchestra.toml").write_text(working, encoding="utf-8")
    previewed = preview(root, "project", {"agents.cooldown_s": 9}, revision="HEAD")
    assert previewed.changes[0].value == 9


def test_settings_errors_omit_raw_values(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    with pytest.raises(ProjectConfigError) as excinfo:
        preview(root, "project", {"deliver.sandbox": "secret-sandbox"})
    message = str(excinfo.value)
    assert "deliver.sandbox" in message
    assert "secret-sandbox" not in message
    with pytest.raises(ProjectConfigError) as excinfo:
        preview(root, "project", {"deliver.sandbox_writable_paths": ["secret-path"]})
    message = str(excinfo.value)
    assert "deliver.sandbox_writable_paths" in message
    assert "secret-path" not in message
    agents = _repo(
        tmp_path / "agents",
        BASE
        + """
[agents]
tier_order = ["light"]

[agents.runners.small]
adapter = "claude-cli"
model = "s"

[agents.tiers.light]
pool = ["small"]
policy = "preference"

[agents.sizes]
XS = "light"
S = "light"
M = "light"
L = "light"
XL = "light"

[agents.roles]
repair = "light"
review = "light"
""",
    )
    with pytest.raises(ProjectConfigError) as excinfo:
        preview(
            agents,
            "project",
            {"agents.runners.small.quota": {"window": "secret-window", "max_jobs": 1}},
        )
    message = str(excinfo.value)
    assert "agents.runners.small.quota.window" in message
    assert "secret-window" not in message


def test_home_isolation_for_settings_writes(real_home: Path, tmp_path: Path) -> None:
    root = _repo(tmp_path, BASE)
    real = real_home / ".canon" / "config.toml"
    before = real.read_bytes() if real.exists() else None
    previewed = preview(root, "global", {"deliver.poll_interval_s": 7})
    apply(root, "global", {"deliver.poll_interval_s": 7}, previewed.expected_revision)
    written = Path.home() / ".canon" / "config.toml"
    assert written.is_file()
    after = real.read_bytes() if real.exists() else None
    assert after == before
