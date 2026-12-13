from __future__ import annotations

from helpers import section_text

DELIVER = section_text("deliver")


def test_order_deliver_runs_phase_verify_before_review_repair_and_land() -> None:
    flat = " ".join(DELIVER.split())
    assert flat.index("phase-verify") < flat.index("the review")
    assert flat.index("the review") < flat.index("the repair")
    assert flat.index("the repair") < flat.index("writes the Outcome")
    assert flat.index("writes the Outcome") < flat.index("lands a pull request")
    assert "orchestra repair plan" not in flat
    assert "orchestra land --phase" not in flat
