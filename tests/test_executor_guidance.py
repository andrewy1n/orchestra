from __future__ import annotations

from helpers import section_text


def test_executor_guidance_preserves_overrides_and_wave_consistency() -> None:
    kinds = " ".join(section_text("kinds-and-focus").split())

    assert "optional `inline` or" in kinds
    assert "overrides in one wave must agree." in kinds
    assert "Every task in a wave uses the same executor." in kinds
