from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

from orchestra.tools.errors import ToolError, ToolNotFoundError, ToolTimeoutError, ToolVersionError

if TYPE_CHECKING:
    from orchestra.tools.cli_tool import (
        CliTool,
        JsonValue,
        ProcessHandle,
        RunFn,
        RunTimeout,
        run_subprocess,
    )
    from orchestra.tools.git import (
        Absent,
        BranchState,
        Git,
        GitResult,
        Merged,
        MergeResult,
        ReadFailed,
        Unmerged,
        branch_state,
    )
    from orchestra.tools.version import Version

__all__ = [
    "Absent",
    "BranchState",
    "CliTool",
    "Git",
    "GitResult",
    "JsonValue",
    "MergeResult",
    "Merged",
    "ProcessHandle",
    "ReadFailed",
    "RunFn",
    "RunTimeout",
    "ToolError",
    "ToolNotFoundError",
    "ToolTimeoutError",
    "ToolVersionError",
    "Unmerged",
    "Version",
    "branch_state",
    "run_subprocess",
]

_EXPORT_MODULES = {
    "CliTool": "orchestra.tools.cli_tool",
    "JsonValue": "orchestra.tools.cli_tool",
    "ProcessHandle": "orchestra.tools.cli_tool",
    "RunFn": "orchestra.tools.cli_tool",
    "RunTimeout": "orchestra.tools.cli_tool",
    "run_subprocess": "orchestra.tools.cli_tool",
    "Absent": "orchestra.tools.git",
    "BranchState": "orchestra.tools.git",
    "Git": "orchestra.tools.git",
    "GitResult": "orchestra.tools.git",
    "Merged": "orchestra.tools.git",
    "MergeResult": "orchestra.tools.git",
    "ReadFailed": "orchestra.tools.git",
    "Unmerged": "orchestra.tools.git",
    "branch_state": "orchestra.tools.git",
    "Version": "orchestra.tools.version",
}


def __getattr__(name: str) -> object:
    module_name = _EXPORT_MODULES.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value: object = getattr(import_module(module_name), name)
    globals()[name] = value
    return value
