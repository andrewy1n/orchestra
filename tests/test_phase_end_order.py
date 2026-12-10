from __future__ import annotations

from helpers import section_text

DELIVER = section_text("deliver")


def test_order_deliver_runs_phase_verify_before_reviewer_and_land() -> None:
    flat = " ".join(DELIVER.split())
    assert flat.index("phase-verify") < flat.index("independent reviewer")
    assert flat.index("independent reviewer") < flat.index("orchestra repair plan")
    assert flat.index("orchestra repair plan") < flat.index("orchestra land --phase")
