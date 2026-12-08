from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DELIVER = (ROOT / "skills/deliver/SKILL.md").read_text(encoding="utf-8")


def test_order_deliver_runs_phase_verify_before_reviewer_and_land() -> None:
    flat = " ".join(DELIVER.split())
    assert flat.index("phase-verify") < flat.index("independent reviewer")
    assert flat.index("independent reviewer") < flat.index("orchestra repair plan")
    assert flat.index("orchestra repair plan") < flat.index("orchestra land --phase")
