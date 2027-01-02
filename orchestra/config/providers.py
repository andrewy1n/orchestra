"""Optional provider discovery types and the adapter listing entry point."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol, runtime_checkable

from orchestra.canon.extensions import PluginRegistration, scope_registrations
from orchestra.canon.types import JsonObject

CatalogStatus = Literal["available", "unavailable"]
SignInState = Literal["signed-in", "signed-out", "unavailable"]
DISCOVERY_TIMEOUT_S: float = 10.0


@dataclass(frozen=True)
class ModelCatalog:
    status: CatalogStatus
    models: tuple[str, ...] = ()
    reason: str | None = None

    def __post_init__(self) -> None:
        if self.status == "unavailable":
            if not self.reason:
                raise ValueError("unavailable catalog requires a non-empty reason")
            return
        if self.reason is not None:
            raise ValueError("available catalog cannot carry a reason")

    @classmethod
    def available(cls, models: tuple[str, ...] = ()) -> ModelCatalog:
        return cls("available", models, None)

    @classmethod
    def unavailable(cls, reason: str) -> ModelCatalog:
        return cls("unavailable", (), reason)

    def as_json(self) -> JsonObject:
        return {"status": self.status, "models": list(self.models), "reason": self.reason}


@dataclass(frozen=True)
class ProviderDiscovery:
    installed: bool | None
    sign_in: SignInState
    login_instruction: str | None
    models: ModelCatalog
    sign_in_reason: str | None = None

    def __post_init__(self) -> None:
        if self.sign_in == "unavailable":
            if not self.sign_in_reason:
                raise ValueError("unavailable sign-in requires a non-empty sign_in_reason")
            return
        if self.sign_in_reason is not None:
            raise ValueError("sign_in_reason is only set when sign-in is unavailable")


@dataclass(frozen=True)
class ProviderInfo:
    id: str
    installed: bool | None
    sign_in: SignInState
    login_instruction: str | None
    enabled: bool
    models: ModelCatalog
    sign_in_reason: str | None = None

    def __post_init__(self) -> None:
        if self.sign_in == "unavailable":
            if not self.sign_in_reason:
                raise ValueError("unavailable sign-in requires a non-empty sign_in_reason")
            return
        if self.sign_in_reason is not None:
            raise ValueError("sign_in_reason is only set when sign-in is unavailable")

    def as_json(self) -> JsonObject:
        return {
            "id": self.id,
            "installed": self.installed,
            "sign_in": self.sign_in,
            "sign_in_reason": self.sign_in_reason,
            "login_instruction": self.login_instruction,
            "enabled": self.enabled,
            "models": self.models.as_json(),
        }


@dataclass(frozen=True)
class ProvidersResult:
    worktree: str
    revision: str | None
    providers: tuple[ProviderInfo, ...]

    def as_json(self) -> JsonObject:
        return {
            "worktree": self.worktree,
            "revision": self.revision,
            "providers": [provider.as_json() for provider in self.providers],
        }


@runtime_checkable
class ProviderDiscoverer(Protocol):
    def discover(self, cwd: Path) -> ProviderDiscovery: ...


def discover_providers(cwd: Path, *, enabled: Collection[str] = ()) -> tuple[ProviderInfo, ...]:
    registrations = sorted(
        scope_registrations("conductor.agent"),
        key=lambda registration: registration.descriptor.plugin_id,
    )
    return tuple(_discover_one(registration, cwd, enabled) for registration in registrations)


def _discover_one(
    registration: PluginRegistration, cwd: Path, enabled: Collection[str]
) -> ProviderInfo:
    plugin_id = registration.descriptor.plugin_id
    try:
        factory = registration.load()
        if not callable(factory):
            raise TypeError(f"provider {plugin_id!r} is not constructible")
        instance = factory()
    except Exception as exc:  # noqa: BLE001 -- one bad plugin is listed as unavailable
        return _unavailable_provider(plugin_id, enabled, f"provider load failed: {exc}")
    if not isinstance(instance, ProviderDiscoverer) or not callable(instance.discover):
        return _unavailable_provider(plugin_id, enabled, "provider does not support discovery")
    try:
        discovery = instance.discover(cwd)
        return ProviderInfo(
            id=plugin_id,
            installed=discovery.installed,
            sign_in=discovery.sign_in,
            login_instruction=discovery.login_instruction,
            enabled=plugin_id in enabled,
            models=discovery.models,
            sign_in_reason=discovery.sign_in_reason,
        )
    except Exception as exc:  # noqa: BLE001 -- one bad plugin is listed as unavailable
        return _unavailable_provider(plugin_id, enabled, f"discovery failed: {exc}")


def _unavailable_provider(plugin_id: str, enabled: Collection[str], reason: str) -> ProviderInfo:
    return ProviderInfo(
        id=plugin_id,
        installed=None,
        sign_in="unavailable",
        login_instruction=None,
        enabled=plugin_id in enabled,
        models=ModelCatalog.unavailable(reason),
        sign_in_reason=reason,
    )
