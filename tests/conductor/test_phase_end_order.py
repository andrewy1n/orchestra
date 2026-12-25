from __future__ import annotations

from helpers import section_text

DELIVER = section_text("deliver")


def test_order_deliver_runs_the_review_before_phase_verify_and_land() -> None:
    flat = " ".join(DELIVER.split())
    assert flat.index("the review") < flat.index("phase-verify")
    assert flat.index("phase-verify") < flat.index("the repair")
    assert flat.index("the repair") < flat.index("writes the Outcome")
    assert flat.index("writes the Outcome") < flat.index("lands a pull request")
    assert "orchestra repair plan" not in flat
    assert "orchestra land --phase" not in flat
