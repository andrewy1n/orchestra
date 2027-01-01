"""Typed settings resolution, origins, and static field declarations."""

from __future__ import annotations

from pathlib import Path

import pytest

from orchestra.canon.config import CONFIG_FIELDS, SettingField
from orchestra.canon.errors import StoreError
from orchestra.canon.remote import REMOTE_FIELDS, load_remote_config
from orchestra.config.agent_config import (
    AGENT_FIELDS,
    AGENT_MODEL_FIELDS,
    AGENT_PROFILE_FIELDS,
    AGENT_QUOTA_FIELDS,
    AGENT_RUNNER_FIELDS,
    AGENT_TIER_FIELDS,
    load_agent_settings,
    load_agent_settings_at_revision,
)
from orchestra.config.project_config import (
    DELIVER_FIELDS,
    LAND_FIELDS,
    QUEUE_FIELDS,
    ProjectConfigError,
    load_project_config,
    load_project_config_at_revision,
)
from orchestra.config.resolve import resolve_revision, resolve_worktree
from orchestra.tools.git import Git

BASE = '[verify.unit]\nrunner = ["pytest", "{tests}", "--junitxml={report}"]\n'
AGENTS = """
[agents]
tier_order = ["light"]

[agents.runners.small]
adapter = "claude-cli"
model = "project-model"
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
"""


def _repo(tmp_path: Path, text: str = BASE) -> Path:
    root = tmp_path / "repo"
    root.mkdir(parents=True)
    Git(root).text("init", "-q")
    Git(root).text("config", "user.email", "test@example.com")
    Git(root).text("config", "user.name", "test")
    (root / "orchestra.toml").write_text(text, encoding="utf-8")
    Git(root).text("add", "orchestra.toml")
    Git(root).text("commit", "-qm", "config")
    return root


def _names(fields: tuple[SettingField, ...]) -> tuple[str, ...]:
    return tuple(field.name for field in fields)


def test_setting_fields_cover_each_declared_domain() -> None:
    domains = (
        DELIVER_FIELDS,
        LAND_FIELDS,
        QUEUE_FIELDS,
        AGENT_FIELDS,
        AGENT_RUNNER_FIELDS,
        AGENT_MODEL_FIELDS,
        AGENT_QUOTA_FIELDS,
        AGENT_TIER_FIELDS,
        AGENT_PROFILE_FIELDS,
        CONFIG_FIELDS,
        REMOTE_FIELDS,
    )
    assert _names(DELIVER_FIELDS) == (
        "adapter",
        "model",
        "job_timeout_s",
        "fix_retries",
        "poll_interval_s",
        "sandbox",
        "sandbox_writable_paths",
        "worktree_setup",
        "builder_checks",
    )
    assert _names(LAND_FIELDS) == (
        "adapter",
        "merge",
        "ui",
        "milestone",
        "config",
        "merge_timeout_s",
    )
    assert _names(QUEUE_FIELDS) == ("shutdown_timeout_s", "parallel")
    assert _names(AGENT_FIELDS) == (
        "runners",
        "enabled_providers",
        "models",
        "tier_order",
        "tiers",
        "sizes",
        "profiles",
        "roles",
        "quota_wait_max_s",
        "pause_after_faults",
        "cooldown_s",
    )
    assert _names(AGENT_RUNNER_FIELDS) == (
        "adapter",
        "model",
        "tags",
        "context",
        "weight",
        "quota",
    )
    assert _names(AGENT_MODEL_FIELDS) == (
        "provider",
        "model",
        "tags",
        "context",
        "weight",
        "quota",
    )
    assert _names(AGENT_QUOTA_FIELDS) == ("window", "max_jobs")
    assert _names(AGENT_TIER_FIELDS) == ("pool", "models", "policy", "weights")
    assert _names(AGENT_PROFILE_FIELDS) == ("pool", "min_context")
    assert _names(CONFIG_FIELDS) == ("format", "schemas", "settings", "backend")
    assert _names(REMOTE_FIELDS) == ("backend", "sync_url", "auth_token_env", "auth_token_file")
    for fields in domains:
        for field in fields:
            assert field.description
            if field.name not in {"merge_timeout_s", "shutdown_timeout_s"}:
                assert field.inherits is None
    assert LAND_FIELDS[-1].inherits == "deliver.job_timeout_s"
    assert QUEUE_FIELDS[0].inherits == "deliver.job_timeout_s"
    assert LAND_FIELDS[-1].default is None
    assert QUEUE_FIELDS[0].default is None
    assert QUEUE_FIELDS[1].default == 1
    assert QUEUE_FIELDS[1].inherits is None


def test_parsers_read_declared_names_and_still_refuse_unknown_keys(tmp_path: Path) -> None:
    root = _repo(tmp_path, BASE + "\n[deliver]\njob_timeout_s = 5\n")
    assert load_project_config(root).deliver.job_timeout_s == 5
    (root / "orchestra.toml").write_text(BASE + "\n[deliver]\nunknown = 1\n", encoding="utf-8")
    with pytest.raises(ProjectConfigError, match="deliver has an unknown key"):
        load_project_config(root)
    (root / "orchestra.toml").write_text(BASE + "\n[queue]\nunknown = 1\n", encoding="utf-8")
    with pytest.raises(ProjectConfigError, match="queue has an unknown key"):
        load_project_config(root)
    (root / "orchestra.toml").write_text(
        BASE + "\n[agents]\nextra = 1\nrunners = {}\n", encoding="utf-8"
    )
    with pytest.raises(ProjectConfigError, match="agents has an unknown key"):
        load_agent_settings(root, root)
    (tmp_path / "remote.json").write_text(
        '{"backend": "turso", "sync_url": "libsql://example", "extra": true}',
        encoding="utf-8",
    )
    with pytest.raises(StoreError, match="unknown keys"):
        load_remote_config(tmp_path, require_token=False)


def test_resolver_matches_the_existing_loaders(tmp_path: Path) -> None:
    root = _repo(
        tmp_path,
        BASE
        + "\n[deliver]\njob_timeout_s = 12\nfix_retries = 1\npoll_interval_s = 3\n"
        + "\n[land]\nmerge_timeout_s = 7\n\n[queue]\nshutdown_timeout_s = 4\n"
        + AGENTS,
    )
    (root / "orchestra.local.toml").write_text(
        '[agents.runners.small]\nmodel = "local-model"\n', encoding="utf-8"
    )
    resolved = resolve_worktree(root, root)
    assert resolved.project == load_project_config(root)
    assert resolved.agents == load_agent_settings(root, root)
    revision = resolve_revision(root, "HEAD")
    assert revision.project == load_project_config_at_revision(root, "HEAD")
    assert revision.agents == load_agent_settings_at_revision(root, "HEAD")
    assert resolved.agents.runners["small"].model == "local-model"


def test_worktree_resolution_reads_each_source_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path, BASE + AGENTS)
    (root / "orchestra.local.toml").write_text(
        '[agents.runners.small]\nmodel = "local-model"\n', encoding="utf-8"
    )
    reads: list[str] = []
    original = Path.read_text

    def counted(self: Path, encoding: str | None = None, errors: str | None = None) -> str:
        reads.append(self.name)
        return original(self, encoding=encoding, errors=errors)

    monkeypatch.setattr(Path, "read_text", counted)
    resolve_worktree(root, root)
    assert reads.count("orchestra.toml") == 1
    assert reads.count("orchestra.local.toml") == 1


def test_revision_resolution_ignores_worktree_edits(tmp_path: Path) -> None:
    root = _repo(tmp_path, BASE + "\n[deliver]\njob_timeout_s = 11\n")
    first = Git(root).text("rev-parse", "HEAD").strip()
    (root / "orchestra.toml").write_text(
        BASE + "\n[deliver]\njob_timeout_s = 22\n", encoding="utf-8"
    )
    Git(root).text("add", "orchestra.toml")
    Git(root).text("commit", "-qm", "second")
    second = Git(root).text("rev-parse", "HEAD").strip()
    (root / "orchestra.toml").write_text(
        BASE + "\n[deliver]\njob_timeout_s = 33\n", encoding="utf-8"
    )
    edited = resolve_worktree(root, root)
    pinned = resolve_revision(root, first)
    later = resolve_revision(root, second)
    assert edited.deliver.job_timeout_s == 33
    assert pinned.deliver.job_timeout_s == 11
    assert later.deliver.job_timeout_s == 22
    assert pinned.commit == first
    assert pinned.origins["deliver.job_timeout_s"].commit == first
    assert edited.origins["deliver.job_timeout_s"].commit is None


def test_local_values_override_project_leaves(tmp_path: Path) -> None:
    root = _repo(tmp_path, BASE + AGENTS)
    (root / "orchestra.local.toml").write_text(
        '[agents.runners.small]\nmodel = "local-model"\ntags = ["local"]\n',
        encoding="utf-8",
    )
    resolved = resolve_worktree(root, root)
    model = resolved.origins["agents.runners.small.model"]
    tags = resolved.origins["agents.runners.small.tags"]
    adapter = resolved.origins["agents.runners.small.adapter"]
    assert model.layer == "local"
    assert model.file is not None and model.file.endswith("orchestra.local.toml")
    assert tags.layer == "local"
    assert adapter.layer == "project"
    assert adapter.key == "agents.runners.small.adapter"


def test_missing_and_invalid_sources_raise_and_return_nothing(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    (root / "orchestra.toml").unlink()
    with pytest.raises(ProjectConfigError, match="required project config is missing"):
        resolve_worktree(root, root)
    root = _repo(tmp_path / "other")
    with pytest.raises(ProjectConfigError, match="cannot resolve commit"):
        resolve_revision(root, "missing-revision")
    (root / "orchestra.local.toml").write_text("[agents\n", encoding="utf-8")
    with pytest.raises(ProjectConfigError, match="invalid TOML"):
        resolve_worktree(root, root)
    (root / "orchestra.local.toml").write_text("", encoding="utf-8")
    Git(root).text("add", "orchestra.local.toml")
    with pytest.raises(ProjectConfigError, match="git tracks"):
        resolve_worktree(root, root)


def test_undecodable_sources_raise_project_config_error(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    (root / "orchestra.toml").write_bytes(b"\xff\xfe not utf-8")
    with pytest.raises(ProjectConfigError, match="cannot decode"):
        resolve_worktree(root, root)
    with pytest.raises(ProjectConfigError, match="cannot decode"):
        load_agent_settings(root, root)
    with pytest.raises(ProjectConfigError, match="cannot decode"):
        load_project_config(root)
    root = _repo(tmp_path / "local")
    (root / "orchestra.local.toml").write_bytes(b"\xff\xfe")
    with pytest.raises(ProjectConfigError, match="cannot decode"):
        resolve_worktree(root, root)
    with pytest.raises(ProjectConfigError, match="cannot decode"):
        resolve_revision(root, "HEAD")
    root = _repo(tmp_path / "revision")
    (root / "orchestra.toml").write_bytes(BASE.encode("utf-8") + b"\n# \xff\n")
    Git(root).text("add", "orchestra.toml")
    Git(root).text("commit", "-qm", "invalid comment")
    bad_comment = Git(root).text("rev-parse", "HEAD")
    (root / "orchestra.toml").write_bytes(BASE.encode("utf-8") + b'\n[deliver]\nmodel = "ok\xff"\n')
    Git(root).text("add", "orchestra.toml")
    Git(root).text("commit", "-qm", "invalid string")
    bad_string = Git(root).text("rev-parse", "HEAD")
    (root / "orchestra.toml").write_text(BASE, encoding="utf-8")
    Git(root).text("add", "orchestra.toml")
    Git(root).text("commit", "-qm", "valid")
    with pytest.raises(ProjectConfigError, match="cannot decode"):
        resolve_revision(root, bad_comment)
    with pytest.raises(ProjectConfigError, match="cannot decode"):
        resolve_revision(root, bad_string)
    with pytest.raises(ProjectConfigError, match="cannot decode"):
        load_agent_settings_at_revision(root, bad_comment)
    with pytest.raises(ProjectConfigError, match="cannot decode"):
        load_project_config_at_revision(root, bad_string)


def test_absent_local_file_adds_no_layer(tmp_path: Path) -> None:
    root = _repo(tmp_path, BASE + AGENTS)
    resolved = resolve_worktree(root, root)
    assert all(origin.layer != "local" for origin in resolved.origins.values())


def test_unset_operational_values_and_waits_have_default_origins(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    resolved = resolve_worktree(root, root)
    for key in (
        "deliver.job_timeout_s",
        "deliver.fix_retries",
        "deliver.poll_interval_s",
        "land.merge_timeout_s",
        "queue.shutdown_timeout_s",
        "queue.parallel",
    ):
        origin = resolved.origins[key]
        assert origin.layer == "default"
        assert origin.file is None
        assert origin.commit is None
    assert resolved.origins["land.merge_timeout_s"].key == "deliver.job_timeout_s"
    assert resolved.origins["queue.shutdown_timeout_s"].key == "deliver.job_timeout_s"
    assert resolved.origins["queue.parallel"].key == "queue.parallel"
    assert resolved.queue_parallel == 1
    assert resolved.merge_timeout_s == resolved.deliver.job_timeout_s
    assert resolved.shutdown_timeout_s == resolved.deliver.job_timeout_s


def test_inherited_waits_follow_job_timeout_origin(tmp_path: Path) -> None:
    root = _repo(tmp_path, BASE + "\n[deliver]\njob_timeout_s = 15\n")
    resolved = resolve_worktree(root, root)
    job = resolved.origins["deliver.job_timeout_s"]
    for key in ("land.merge_timeout_s", "queue.shutdown_timeout_s"):
        origin = resolved.origins[key]
        assert origin.layer == job.layer == "project"
        assert origin.file == job.file
        assert origin.key == "deliver.job_timeout_s"
    assert resolved.merge_timeout_s == 15
    assert resolved.shutdown_timeout_s == 15


def test_single_runner_origins_come_from_deliver_keys(tmp_path: Path) -> None:
    root = _repo(tmp_path, BASE + '\n[deliver]\nadapter = "codex"\nmodel = "m"\n')
    resolved = resolve_worktree(root, root)
    adapter = resolved.origins["agents.runners.codex.adapter"]
    model = resolved.origins["agents.runners.codex.model"]
    assert adapter.key == "deliver.adapter"
    assert adapter.layer == "project"
    assert model.key == "deliver.model"
    assert model.layer == "project"
    for key in (
        "agents.runners.codex.tags",
        "agents.runners.codex.context",
        "agents.runners.codex.weight",
        "agents.runners.codex.quota",
        "agents.enabled_providers",
        "agents.models",
        "agents.tier_order",
        "agents.tiers.default.pool",
        "agents.tiers.default.models",
        "agents.tiers.default.policy",
        "agents.tiers.default.weights",
        "agents.sizes.XS",
        "agents.roles.repair",
        "agents.roles.review",
        "agents.quota_wait_max_s",
        "agents.pause_after_faults",
        "agents.cooldown_s",
    ):
        origin = resolved.origins[key]
        assert origin.layer == "default"
        assert origin.file is None
        assert origin.commit is None
        assert origin.key == key


def test_omitted_agent_leaves_have_default_origins(tmp_path: Path) -> None:
    root = _repo(tmp_path, BASE + AGENTS)
    resolved = resolve_worktree(root, root)
    for key in (
        "agents.runners.small.context",
        "agents.runners.small.weight",
        "agents.runners.small.quota",
        "agents.enabled_providers",
        "agents.models",
        "agents.tiers.light.models",
        "agents.tiers.light.weights",
        "agents.quota_wait_max_s",
        "agents.pause_after_faults",
        "agents.cooldown_s",
    ):
        origin = resolved.origins[key]
        assert origin.layer == "default"
        assert origin.file is None
        assert origin.commit is None
        assert origin.key == key
    assert resolved.origins["agents.runners.small.adapter"].layer == "project"
    assert resolved.origins["agents.runners.small.tags"].layer == "project"
    assert resolved.origins["agents.sizes.M"].layer == "project"
    assert resolved.origins["agents.tiers.light.policy"].layer == "project"


def test_real_project_resolves_from_this_checkout() -> None:
    root = Path(__file__).resolve().parents[2]
    primary = Git(root).primary_checkout()
    resolved = resolve_worktree(root, primary)
    assert resolved.project == load_project_config(root)
    assert resolved.agents == load_agent_settings(root, primary)


def test_new_wait_fields_must_be_positive_integers(tmp_path: Path) -> None:
    root = _repo(tmp_path, BASE + "\n[land]\nmerge_timeout_s = 0\n")
    with pytest.raises(ProjectConfigError, match=r"land\.merge_timeout_s"):
        load_project_config(root)
    (root / "orchestra.toml").write_text(
        BASE + '\n[queue]\nshutdown_timeout_s = "no"\n', encoding="utf-8"
    )
    with pytest.raises(ProjectConfigError, match=r"queue\.shutdown_timeout_s"):
        load_project_config(root)
