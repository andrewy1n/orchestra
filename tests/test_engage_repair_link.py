from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ALIGN = (ROOT / "skills" / "align" / "SKILL.md").read_text(encoding="utf-8")


def test_align_does_not_name_the_repair_link_record() -> None:
    assert "conductor:repair-link" not in ALIGN


def test_align_names_phase_outlines_without_a_repair_link() -> None:
    assert "score:phase" in ALIGN
    assert "conductor:repair-link" not in ALIGN


@pytest.mark.parametrize(
    "cause", ["spec-gap", "verification-miss", "requirement-change", "no-phase"]
)
def test_align_does_not_name_retired_repair_link_causes(cause: str) -> None:
    assert f"`{cause}`" not in ALIGN
