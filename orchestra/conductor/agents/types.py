"""One agent job, its result and the adapter that runs it."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol, runtime_checkable

from orchestra.tools.cli_tool import LaunchHook

JobRole = Literal[
    "build", "batch", "fix", "resolve", "repair", "review", "outcome", "triage", "plan", "tour"
]
ToolMode = Literal["read-only", "edit"]
Status = Literal["ok", "error", "timeout"]
ErrorKind = Literal["none", "rate_limit", "auth", "crash", "output"]

READ_ONLY_ROLES: tuple[JobRole, ...] = ("review", "outcome", "triage", "plan")


@dataclass(frozen=True)
class AgentJob:
    role: JobRole
    prompt_file: Path
    cwd: Path
    extra_dirs: tuple[Path, ...]
    allowed_paths: tuple[str, ...]
    tools: ToolMode
    model: str | None
    timeout_s: int
    transcript_file: Path
    sandbox: bool = False
    sandbox_writable_paths: tuple[Path, ...] = ()
    extra_env: Mapping[str, str] = field(default_factory=lambda: {})
    launch: LaunchHook | None = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class AgentResult:
    status: Status
    error_kind: ErrorKind
    final_text: str
    runner: str
    model: str | None = None
    files_changed: list[str] = field(default_factory=lambda: [])
    tokens_total: int | None = None
    cost_usd: float | None = None
    duration_s: float = 0.0
    transcript: Path | None = None
    opened_paths: list[str] = field(default_factory=lambda: [])


@runtime_checkable
class AgentAdapter(Protocol):
    def run(self, job: AgentJob) -> AgentResult: ...
