from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from orchestra.canon.extensions import PluginCatalogError
from orchestra.config.providers import (
    ModelCatalog,
    ProviderDiscovery,
    ProviderInfo,
    ProvidersResult,
    discover_providers,
)


def _registration(plugin_id: str, factory: object) -> SimpleNamespace:
    return SimpleNamespace(
        descriptor=SimpleNamespace(plugin_id=plugin_id),
        load=lambda: factory,
    )


def test_available_empty_catalog_is_distinct_from_unavailable() -> None:
    empty = ModelCatalog.available(())
    missing = ModelCatalog.unavailable("model discovery is not supported")

    assert empty.status == "available"
    assert empty.models == ()
    assert empty.reason is None
    assert missing.status == "unavailable"
    assert missing.models == ()
    assert missing.reason == "model discovery is not supported"
    assert empty.as_json() == {"status": "available", "models": [], "reason": None}
    assert missing.as_json() == {
        "status": "unavailable",
        "models": [],
        "reason": "model discovery is not supported",
    }


def test_unavailable_catalog_requires_a_reason() -> None:
    with pytest.raises(ValueError, match="non-empty reason"):
        ModelCatalog.unavailable("")


def test_provider_info_json_includes_sign_in_reason() -> None:
    info = ProviderInfo(
        id="codex",
        installed=None,
        sign_in="unavailable",
        login_instruction=None,
        enabled=True,
        models=ModelCatalog.unavailable("provider load failed: boom"),
        sign_in_reason="provider load failed: boom",
    )

    assert info.as_json() == {
        "id": "codex",
        "installed": None,
        "sign_in": "unavailable",
        "sign_in_reason": "provider load failed: boom",
        "login_instruction": None,
        "enabled": True,
        "models": {
            "status": "unavailable",
            "models": [],
            "reason": "provider load failed: boom",
        },
    }


def test_providers_result_json_lists_providers() -> None:
    info = ProviderInfo(
        id="cursor",
        installed=True,
        sign_in="signed-in",
        login_instruction="cursor-agent login",
        enabled=False,
        models=ModelCatalog.available(("gpt-5",)),
    )
    result = ProvidersResult(worktree="/tmp/tree", revision="abc", providers=(info,))

    payload = result.as_json()
    assert payload["worktree"] == "/tmp/tree"
    assert payload["revision"] == "abc"
    providers = payload["providers"]
    assert isinstance(providers, list)
    assert providers[0] == info.as_json()


def test_discover_providers_reports_unsupported_discovery_and_enabled_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class RunOnly:
        def run(self, job: object) -> object:
            del job
            return None

    class Discovering:
        def discover(self, cwd: Path) -> ProviderDiscovery:
            del cwd
            return ProviderDiscovery(
                installed=True,
                sign_in="signed-out",
                login_instruction="acme login",
                models=ModelCatalog.available(("acme-1", "acme-1")),
            )

    monkeypatch.setattr(
        "orchestra.config.providers.scope_registrations",
        lambda _scope: (
            _registration("zeta", Discovering),
            _registration("acme", RunOnly),
        ),
    )

    found = discover_providers(tmp_path, enabled=("zeta",))

    assert [item.id for item in found] == ["acme", "zeta"]
    assert found[0].installed is None
    assert found[0].sign_in == "unavailable"
    assert found[0].sign_in_reason == "provider does not support discovery"
    assert found[0].models == ModelCatalog.unavailable("provider does not support discovery")
    assert found[0].enabled is False
    assert found[1].installed is True
    assert found[1].sign_in == "signed-out"
    assert found[1].login_instruction == "acme login"
    assert found[1].models.models == ("acme-1", "acme-1")
    assert found[1].enabled is True


def test_discover_providers_isolates_factory_and_discovery_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Healthy:
        def discover(self, cwd: Path) -> ProviderDiscovery:
            del cwd
            return ProviderDiscovery(
                installed=True,
                sign_in="signed-in",
                login_instruction="ok login",
                models=ModelCatalog.available(()),
            )

    class BrokenDiscover:
        def discover(self, cwd: Path) -> ProviderDiscovery:
            del cwd
            raise RuntimeError("discover exploded")

    def load_broken() -> object:
        raise RuntimeError("factory exploded")

    monkeypatch.setattr(
        "orchestra.config.providers.scope_registrations",
        lambda _scope: (
            SimpleNamespace(
                descriptor=SimpleNamespace(plugin_id="broken-load"),
                load=load_broken,
            ),
            _registration("broken-discover", BrokenDiscover),
            _registration("healthy", Healthy),
        ),
    )

    found = {item.id: item for item in discover_providers(tmp_path)}

    assert found["healthy"].sign_in == "signed-in"
    assert found["broken-load"].installed is None
    assert found["broken-load"].sign_in == "unavailable"
    assert found["broken-load"].sign_in_reason == "provider load failed: factory exploded"
    assert found["broken-load"].models.reason == "provider load failed: factory exploded"
    assert found["broken-discover"].sign_in_reason == "discovery failed: discover exploded"
    assert found["broken-discover"].models.reason == "discovery failed: discover exploded"


def test_discover_providers_propagates_plugin_catalog_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(_scope: str) -> tuple[()]:
        raise PluginCatalogError("duplicate plugin id")

    monkeypatch.setattr("orchestra.config.providers.scope_registrations", boom)

    with pytest.raises(PluginCatalogError, match="duplicate plugin id"):
        discover_providers(tmp_path)
