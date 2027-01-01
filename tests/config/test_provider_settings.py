from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest

from orchestra.canon.extensions import PluginCatalogError
from orchestra.cli import main
from orchestra.conductor.briefs.command_writes import READ_ONLY
from orchestra.config.providers import ModelCatalog, ProviderInfo
from orchestra.config.settings import (
    DescribeResult,
    SettingEntry,
    apply,
    describe,
    preview,
    providers,
    reset,
    validate,
)
from orchestra.tools.git import Git

BASE = '[verify.unit]\nrunner = ["pytest", "{tests}", "--junitxml={report}"]\n'
AGENTS = """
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
MODELS = """
[agents]
enabled_providers = ["codex"]
tier_order = ["light"]

[[agents.models]]
provider = "codex"
model = "gpt-5"
tags = ["fast"]
quota = { window = "1h", max_jobs = 2 }

[agents.tiers.light]
models = ["codex:gpt-5"]
policy = "weighted"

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


def _repo(tmp_path: Path, text: str) -> Path:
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


def test_describe_validate_preview_apply_and_reset_cover_the_new_leaves(tmp_path: Path) -> None:
    root = _repo(tmp_path, BASE + AGENTS)
    described = describe(root)
    keys = [item.key for item in described.settings]
    assert "agents.enabled_providers" in keys
    assert "agents.models" in keys
    assert "agents.tiers.light.models" in keys
    assert "agents.tiers.light.weights" in keys
    assert _entry(described, "agents.enabled_providers").value == []
    assert _entry(described, "agents.models").value == []
    assert _entry(described, "agents.tiers.light.models").value == []
    assert _entry(described, "agents.tiers.light.weights").value == {}
    assert _entry(described, "agents.enabled_providers").origin.layer == "default"
    assert _entry(described, "agents.tiers.light.weights").allowed_scopes == (
        "project",
        "global",
        "local",
    )
    assert _entry(described, "agents.models").activation == "phase-boundary"

    changes = {
        "agents.enabled_providers": ["codex"],
        "agents.tiers.light.weights": {"small": 2},
    }
    checked = validate(root, "project", changes)
    previewed = preview(root, "project", changes)
    assert checked.valid is True
    assert previewed.changes[0].value == ["codex"]
    applied = apply(root, "project", changes, previewed.expected_revision)
    described = describe(root)
    assert _entry(described, "agents.enabled_providers").value == ["codex"]
    assert _entry(described, "agents.enabled_providers").origin.layer == "project"
    assert _entry(described, "agents.tiers.light.weights").value == {"small": 2}
    reset(root, "project", ["agents.enabled_providers"], applied.revision)
    assert _entry(describe(root), "agents.enabled_providers").value == []


def test_local_origin_overrides_project_for_new_leaves(tmp_path: Path) -> None:
    root = _repo(tmp_path, BASE + AGENTS)
    (root / "orchestra.local.toml").write_text(
        '[agents]\nenabled_providers = ["codex"]\n', encoding="utf-8"
    )
    origin = _entry(describe(root), "agents.enabled_providers").origin
    assert origin.layer == "local"


def test_saved_settings_round_trip_through_the_raw_agents_table(tmp_path: Path) -> None:
    root = _repo(tmp_path, BASE + MODELS)
    described = describe(root)
    models = _entry(described, "agents.models").value
    assert isinstance(models, list)
    first = models[0]
    assert isinstance(first, dict)
    assert first["provider"] == "codex"
    previewed = preview(root, "project", {"agents.enabled_providers": ["codex", "cursor"]})
    apply(
        root,
        "project",
        {"agents.enabled_providers": ["codex", "cursor"]},
        previewed.expected_revision,
    )
    loaded = tomllib.loads((root / "orchestra.toml").read_text(encoding="utf-8"))
    agents = loaded["agents"]
    assert isinstance(agents, dict)
    assert agents["enabled_providers"] == ["codex", "cursor"]
    saved_models = agents["models"]
    assert isinstance(saved_models, list)
    saved = saved_models[0]
    assert isinstance(saved, dict)
    assert saved["model"] == "gpt-5"


def test_agents_models_round_trip_as_inline_tables_with_nested_quota(tmp_path: Path) -> None:
    root = _repo(tmp_path, BASE + AGENTS)
    value = [
        {
            "provider": "codex",
            "model": "gpt-5",
            "tags": ["fast"],
            "quota": {"window": "1h", "max_jobs": 2},
        }
    ]
    previewed = preview(root, "project", {"agents.models": value})
    apply(root, "project", {"agents.models": value}, previewed.expected_revision)
    loaded = tomllib.loads((root / "orchestra.toml").read_text(encoding="utf-8"))
    agents = loaded["agents"]
    assert isinstance(agents, dict)
    assert agents["models"] == value
    described = describe(root)
    metadata = _entry(described, "agents.models").value
    assert isinstance(metadata, list)
    first = metadata[0]
    assert isinstance(first, dict)
    assert first["provider"] == "codex"
    assert first["model"] == "gpt-5"
    assert first["quota"] == {"window": "1h", "max_jobs": 2}
    reset_preview = preview(root, "project", {})
    reset(root, "project", ["agents.models"], reset_preview.expected_revision)
    restored = tomllib.loads((root / "orchestra.toml").read_text(encoding="utf-8"))
    restored_agents = restored.get("agents", {})
    assert isinstance(restored_agents, dict)
    assert "models" not in restored_agents


def test_describe_json_is_plain_for_default_weights_and_model_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    plain = _repo(tmp_path / "plain", BASE + AGENTS)
    payload = describe(plain).as_json()
    json.dumps(payload)
    plain_settings = payload["settings"]
    assert isinstance(plain_settings, list)
    weights = next(
        item["value"]
        for item in plain_settings
        if isinstance(item, dict) and item["key"] == "agents.tiers.light.weights"
    )
    assert weights == {}
    monkeypatch.chdir(plain)
    assert main(["settings", "describe", "--cwd", str(plain)]) == 0
    json.loads(capsys.readouterr().out)

    modeled = _repo(tmp_path / "modeled", BASE + MODELS)
    payload = describe(modeled).as_json()
    json.dumps(payload)
    modeled_settings = payload["settings"]
    assert isinstance(modeled_settings, list)
    models = next(
        item["value"]
        for item in modeled_settings
        if isinstance(item, dict) and item["key"] == "agents.models"
    )
    assert isinstance(models, list)
    assert isinstance(models[0], dict)
    monkeypatch.chdir(modeled)
    assert main(["settings", "describe", "--cwd", str(modeled)]) == 0
    json.loads(capsys.readouterr().out)


def test_settings_providers_cli_prints_sign_in_reason_and_unavailable_catalogs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _repo(tmp_path, BASE + AGENTS)
    info = ProviderInfo(
        id="codex",
        installed=None,
        sign_in="unavailable",
        login_instruction=None,
        enabled=False,
        models=ModelCatalog.unavailable("provider does not support discovery"),
        sign_in_reason="provider does not support discovery",
    )

    def fake_discover(cwd: Path, *, enabled: object = ()) -> tuple[ProviderInfo, ...]:
        del cwd, enabled
        return (info,)

    monkeypatch.setattr("orchestra.config.settings.discover_providers", fake_discover)
    result = providers(root)
    listed = result.as_json()["providers"]
    assert isinstance(listed, list)
    first = listed[0]
    assert isinstance(first, dict)
    models = first["models"]
    assert isinstance(models, dict)
    assert first["sign_in_reason"] == "provider does not support discovery"
    assert models["status"] == "unavailable"
    monkeypatch.chdir(root)
    assert main(["settings", "providers", "--cwd", str(root)]) == 0
    printed = json.loads(capsys.readouterr().out)
    printed_providers = printed["providers"]
    assert isinstance(printed_providers, list)
    printed_first = printed_providers[0]
    assert isinstance(printed_first, dict)
    printed_models = printed_first["models"]
    assert isinstance(printed_models, dict)
    assert printed_first["sign_in_reason"] == "provider does not support discovery"
    assert printed_models["reason"] == "provider does not support discovery"
    assert printed["worktree"] == str(root)


def test_settings_providers_is_read_only_and_documented() -> None:
    assert "settings providers" in READ_ONLY
    cli = Path("docs/cli.md").read_text(encoding="utf-8")
    deliver = Path("docs/deliver.md").read_text(encoding="utf-8")
    plugins = Path("docs/plugins.md").read_text(encoding="utf-8")
    assert "settings providers" in cli
    assert "enabled_providers" in deliver
    assert "agents.enabled_providers" in deliver
    assert "<provider>:<model>" in deliver
    assert "unavailable" in cli
    assert "credentials" in cli
    assert "enabled_providers" in plugins


def test_settings_providers_propagates_plugin_catalog_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path, BASE + AGENTS)

    def boom(_cwd: Path, *, enabled: object = ()) -> tuple[()]:
        del enabled
        raise PluginCatalogError("malformed plugin metadata")

    monkeypatch.setattr("orchestra.config.settings.discover_providers", boom)
    with pytest.raises(PluginCatalogError, match="malformed plugin metadata"):
        providers(root)
