"""CLI wiring for the conductor verbs."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from orchestra.canon.types import Record
from orchestra.conductor.cli import (
    close,
    land,
    levels_commands,
    merge_evidence,
    phase_commands,
    repair_commands,
    wave_commands,
    workflow_commands,
)
from orchestra.conductor.cli.wave_commands import BriefRenderer
from orchestra.conductor.verification.review.repair_brief import ArchitectureContext
from orchestra.tools.command_kit import Command

__all__ = ["BriefRenderer", "ProjectContext", "commands"]

ProjectContext = Callable[[Sequence[Record], str, Sequence[str]], str]


def commands(
    *,
    render_brief: BriefRenderer,
    project_context: ProjectContext,
    architecture_context: ArchitectureContext,
    level_extensions: tuple[Command, ...] = (),
) -> list[Command]:
    return [
        *workflow_commands.commands(),
        *wave_commands.commands(render_brief),
        *land.commands(),
        *merge_evidence.commands(),
        *close.commands(),
        *phase_commands.commands(architecture_context),
        *repair_commands.commands(architecture_context),
        *levels_commands.commands(level_extensions),
    ]
