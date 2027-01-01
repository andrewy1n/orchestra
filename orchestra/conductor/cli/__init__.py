"""CLI wiring for the conductor verbs."""

from __future__ import annotations

from typing import TYPE_CHECKING

from orchestra.conductor.cli import (
    blueprint_commands,
    close,
    coverage_map_commands,
    land,
    levels_commands,
    merge_evidence,
    phase_commands,
    repair_commands,
    timing_commands,
    wave_commands,
    workflow_commands,
)
from orchestra.conductor.cli.wave_commands import BriefRenderer
from orchestra.tools.command_kit import Command

if TYPE_CHECKING:
    from orchestra.conductor.verification.review.repair_brief import ArchitectureContext

__all__ = ["BriefRenderer", "commands"]


def commands(
    *,
    render_brief: BriefRenderer,
    architecture_context: ArchitectureContext,
    level_extensions: tuple[Command, ...] = (),
) -> list[Command]:
    return [
        *workflow_commands.commands(),
        *blueprint_commands.commands(),
        *wave_commands.commands(render_brief),
        *land.commands(),
        *merge_evidence.commands(),
        *close.commands(),
        *coverage_map_commands.commands(),
        *timing_commands.commands(),
        *phase_commands.commands(architecture_context),
        *repair_commands.commands(architecture_context),
        *levels_commands.commands(level_extensions),
    ]
