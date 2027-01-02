from __future__ import annotations

from types import SimpleNamespace

import pytest

import orchestra.canon.extensions as extensions


def _entry_point(name: str, target: str, distribution: str) -> SimpleNamespace:
    metadata_entries = (
        SimpleNamespace(name="v2", value="module:obj", group=extensions.PLUGIN_API_GROUP),
        SimpleNamespace(name=name, value="{}", group=extensions.PLUGIN_CONFIG_GROUP),
    )
    return SimpleNamespace(
        name=name,
        value=target,
        dist=SimpleNamespace(
            read_text=lambda _name: f"Name: {distribution}\nVersion: 1.2.3\n",
            entry_points=metadata_entries,
        ),
        load=lambda: target,
    )


def _install_entries(
    monkeypatch: pytest.MonkeyPatch,
    entries: dict[str, tuple[SimpleNamespace, ...]],
) -> None:
    def discover(*, group: str) -> tuple[SimpleNamespace, ...]:
        return entries.get(group, ())

    monkeypatch.setattr(extensions.metadata, "entry_points", discover)


def test_catalog_lists_same_id_in_separate_scopes_without_loading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loaded: list[str] = []
    idea = _entry_point("shared", "ideas:Source", "idea-provider")
    verify = _entry_point("shared", "verify:Technique", "verify-provider")
    landing = _entry_point("shared", "land:Adapter", "land-provider")
    idea.load = lambda: loaded.append("ideas")
    verify.load = lambda: loaded.append("verify")
    landing.load = lambda: loaded.append("land")
    _install_entries(
        monkeypatch,
        {
            "orchestra.composer.ideas": (idea,),
            "orchestra.tuner.verify": (verify,),
            "orchestra.conductor.land": (landing,),
        },
    )

    descriptors = extensions.list_plugins()

    assert [(item.scope, item.plugin_id) for item in descriptors] == [
        ("composer.ideas", "shared"),
        ("tuner.verify", "shared"),
        ("conductor.land", "shared"),
    ]
    assert loaded == []


def test_catalog_rejects_duplicate_ids_within_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_entries(
        monkeypatch,
        {
            "orchestra.tuner.verify": (
                _entry_point("duplicate", "one:Plugin", "one"),
                _entry_point("duplicate", "two:Plugin", "two"),
            )
        },
    )

    with pytest.raises(extensions.PluginCatalogError, match="duplicate plugin id"):
        extensions.list_plugins("tuner.verify")


def test_resolve_loads_only_the_selected_plugin(monkeypatch: pytest.MonkeyPatch) -> None:
    loaded: list[str] = []
    first = _entry_point("first", "one:Plugin", "one")
    second = _entry_point("second", "two:Plugin", "two")
    first.load = lambda: loaded.append("first")
    second.load = lambda: loaded.append("second")
    _install_entries(monkeypatch, {"orchestra.tuner.verify": (first, second)})

    registration = extensions.resolve_plugin("tuner.verify", "second")

    assert registration.descriptor.distribution == "two"
    assert registration.load() is None
    assert loaded == ["second"]


@pytest.mark.parametrize("plugin_id", ["os", "os:system", "./plugin.py", "../plugin.py"])
@pytest.mark.parametrize("scope", tuple(extensions.PLUGIN_GROUPS))
def test_plugin_selection_rejects_unregistered_module_names_and_paths(
    plugin_id: str, scope: extensions.PluginScope, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_entries(monkeypatch, {})

    with pytest.raises(extensions.PluginCatalogError, match=r"unknown .* plugin"):
        extensions.resolve_plugin(scope, plugin_id)


def test_resolve_rejects_unsupported_api_version(monkeypatch: pytest.MonkeyPatch) -> None:
    plugin = _entry_point("plugin", "plugin:Plugin", "plugin")
    plugin.dist.entry_points = (
        SimpleNamespace(name="v1", value="plugin:Plugin", group=extensions.PLUGIN_API_GROUP),
        SimpleNamespace(name="plugin", value="{}", group=extensions.PLUGIN_CONFIG_GROUP),
    )
    _install_entries(monkeypatch, {"orchestra.tuner.verify": (plugin,)})

    with pytest.raises(extensions.PluginCatalogError, match="unsupported API version '1'"):
        extensions.resolve_plugin("tuner.verify", "plugin")


def test_resolve_requires_an_api_version_marker(monkeypatch: pytest.MonkeyPatch) -> None:
    plugin = _entry_point("plugin", "plugin:Plugin", "plugin")
    plugin.dist.entry_points = (
        SimpleNamespace(name="plugin", value="{}", group=extensions.PLUGIN_CONFIG_GROUP),
    )
    _install_entries(monkeypatch, {"orchestra.tuner.verify": (plugin,)})

    with pytest.raises(
        extensions.PluginCatalogError, match=r"must declare a orchestra\.plugin_api entry"
    ):
        extensions.resolve_plugin("tuner.verify", "plugin")


def test_scoped_config_shape_wins_and_plain_declaration_still_loads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import base64

    def encoded(schema: object) -> str:
        import json

        raw = json.dumps(schema, sort_keys=True, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    scoped_shape = {"type": "object", "required": ["workflow"], "additionalProperties": False}
    plugin = _entry_point("shared", "plugin:Plugin", "plugin")
    plugin.dist.entry_points = (
        SimpleNamespace(name="v2", value="module:obj", group=extensions.PLUGIN_API_GROUP),
        SimpleNamespace(
            name=f"tuner.verify.shared__{encoded(scoped_shape)}",
            value="plugin:Plugin",
            group=extensions.PLUGIN_CONFIG_GROUP,
        ),
        SimpleNamespace(
            name="shared__{}",
            value="plugin:Plugin",
            group=extensions.PLUGIN_CONFIG_GROUP,
        ),
    )
    _install_entries(
        monkeypatch,
        {
            "orchestra.tuner.verify": (plugin,),
        },
    )

    shape = extensions.resolve_plugin("tuner.verify", "shared").descriptor.config_shape
    assert shape == scoped_shape


def test_github_actions_plugins_load_with_their_own_scoped_shapes() -> None:
    evidence = extensions.resolve_plugin("conductor.merge_evidence", "github-actions")
    runner = extensions.resolve_plugin("conductor.check_runner", "github-actions")
    assert evidence.descriptor.config_shape != runner.descriptor.config_shape
    extensions.validate_plugin_config(
        "github-actions", evidence.descriptor.config_shape, {}, key="merge_evidence.config"
    )
    with pytest.raises(extensions.PluginCatalogError, match=r"merge_evidence\.config"):
        extensions.validate_plugin_config(
            "github-actions",
            evidence.descriptor.config_shape,
            {"workflow": "w"},
            key="merge_evidence.config",
        )
    extensions.validate_plugin_config(
        "github-actions",
        runner.descriptor.config_shape,
        {"workflow": "w", "secrets_scan": ["true"]},
        key="verification.runners.remote.config",
    )
    with pytest.raises(extensions.PluginCatalogError, match="missing required fields"):
        extensions.validate_plugin_config(
            "github-actions",
            runner.descriptor.config_shape,
            {"workflow": "w"},
            key="verification.runners.remote.config",
        )


def test_plugin_config_shape_checks_required_fields_and_types(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin = _entry_point("plugin", "plugin:Plugin", "plugin")
    plugin.dist.entry_points = (
        SimpleNamespace(name="v2", value="module:obj", group=extensions.PLUGIN_API_GROUP),
        SimpleNamespace(
            name="plugin",
            value='{"type":"object","properties":{"mode":{"type":"string"}},"required":["mode"],"additionalProperties":false}',
            group=extensions.PLUGIN_CONFIG_GROUP,
        ),
    )
    _install_entries(monkeypatch, {"orchestra.tuner.verify": (plugin,)})
    shape = extensions.resolve_plugin("tuner.verify", "plugin").descriptor.config_shape

    with pytest.raises(extensions.PluginCatalogError, match="missing required fields: mode"):
        extensions.validate_plugin_config("plugin", shape, {})
    with pytest.raises(extensions.PluginCatalogError, match="invalid type"):
        extensions.validate_plugin_config("plugin", shape, {"mode": True})
    with pytest.raises(extensions.PluginCatalogError, match="unknown fields: extra"):
        extensions.validate_plugin_config("plugin", shape, {"mode": "safe", "extra": "x"})
