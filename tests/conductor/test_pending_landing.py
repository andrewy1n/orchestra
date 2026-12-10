from __future__ import annotations

from pathlib import Path

from canon_support import create
from conductor_support import CLOSE_PHASE, URL, make_landed

from orchestra.conductor.landing.landing import (
    has_published_landing,
    landed_head,
    latest_landing,
)


def test_a_pending_landing_is_published_and_closes_after_the_merge(tmp_path: Path) -> None:
    landed = make_landed(tmp_path)
    create(
        landed.project,
        "conductor:landing",
        CLOSE_PHASE,
        {
            "phase": CLOSE_PHASE,
            "effort": "alpha",
            "number": 7,
            "url": URL,
            "head_sha": landed.head,
            "result": "pending",
        },
    )
    records = landed.project.records()
    landing = latest_landing(records, CLOSE_PHASE)

    assert landing is not None
    assert (landing.result, landing.published, landing.head_sha) == ("pending", True, landed.head)
    assert has_published_landing(records, CLOSE_PHASE)
    assert landed_head(records, CLOSE_PHASE) == landed.head
    assert landed.close(landed.states("MERGED")).ready
