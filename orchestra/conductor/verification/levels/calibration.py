"""Resolve the effort kind and blueprint domain that calibrate a phase's plugin checks."""

from __future__ import annotations

from collections.abc import Sequence

from orchestra.canon.types import Record
from orchestra.score.planning.blueprint import current_blueprint
from orchestra.score.planning.effort import current_effort
from orchestra.score.planning.phase import current_phase_model


def phase_calibration(records: Sequence[Record], phase: str) -> tuple[str, str | None]:
    """Return the effort ``kind`` and blueprint ``domain``; raise when the phase or effort is missing.

    The domain is ``None`` for a phase without a blueprint, such as a light phase.
    """
    model = current_phase_model(phase, records)
    if model is None:
        raise ValueError(f"phase {phase!r} not found")
    effort = current_effort(records, model.effort)
    if effort is None:
        raise ValueError(f"effort {model.effort!r} not found for phase {model.subject!r}")
    blueprint = current_blueprint(records, model.subject)
    return effort.kind, blueprint.domain if blueprint is not None else None


def known_calibration(records: Sequence[Record], phase: str) -> tuple[str | None, str | None]:
    """Return the same pair, with ``None`` for any part that does not resolve."""
    model = current_phase_model(phase, records)
    if model is None:
        return None, None
    effort = current_effort(records, model.effort)
    blueprint = current_blueprint(records, model.subject)
    return (
        effort.kind if effort is not None else None,
        blueprint.domain if blueprint is not None else None,
    )
