"""Skills state that phase progress is derived."""

from __future__ import annotations

from helpers import section_text


def test_phase_progress_is_derived() -> None:
    assert "Phase progress is derived" in " ".join(section_text("kinds-and-focus").split())
