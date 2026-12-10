"""The `conductor.agent` plugin group: adapters that run one agent job."""

from __future__ import annotations

from orchestra.canon.extensions import resolve_plugin
from orchestra.conductor.agents.types import (
    READ_ONLY_ROLES,
    AgentAdapter,
    AgentJob,
    AgentResult,
    ErrorKind,
    JobRole,
    Status,
    ToolMode,
)

__all__ = [
    "READ_ONLY_ROLES",
    "AgentAdapter",
    "AgentJob",
    "AgentResult",
    "ErrorKind",
    "JobRole",
    "Status",
    "ToolMode",
    "load_adapter",
]


def load_adapter(name: str) -> AgentAdapter:
    factory = resolve_plugin("conductor.agent", name, key="deliver.adapter").load()
    if not callable(factory):
        raise ValueError(f"agent adapter {name!r} is not constructible")
    adapter = factory()
    if not isinstance(adapter, AgentAdapter):
        raise ValueError(f"agent adapter {name!r} has no run method")
    return adapter
