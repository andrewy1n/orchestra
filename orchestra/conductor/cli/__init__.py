"""CLI wiring for the conductor verbs."""

from __future__ import annotations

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
from orchestra.conductor.phases.workflow.workflow import ProjectContext
from orchestra.conductor.verification.review.repair_brief import ArchitectureContext
from orchestra.tools.command_kit import Command

__all__ = ["BriefRenderer", "commands"]


def commands(
    *,
    render_brief: BriefRenderer,
    project_context: ProjectContext,
    architecture_context: ArchitectureContext,
    level_extensions: tuple[Command, ...] = (),
) -> list[Command]:
    return [
        *workflow_commands.commands(project_context),
        *wave_commands.commands(render_brief),
        *land.commands(),
        *merge_evidence.commands(),
        *close.commands(),
        *phase_commands.commands(architecture_context),
        *repair_commands.commands(architecture_context),
        *levels_commands.commands(level_extensions),
    ]
