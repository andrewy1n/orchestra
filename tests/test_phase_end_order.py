from __future__ import annotations

from pathlib import Path

from helpers import phase_end_text

ROOT = Path(__file__).resolve().parent.parent
PHASE_END = phase_end_text()
DELIVER = (ROOT / "skills/deliver/SKILL.md").read_text(encoding="utf-8")


def test_order_line_runs_phase_checks_before_reviewer() -> None:
    flat = " ".join(PHASE_END.split())
    assert flat.index("→ analyze → phase checks") < flat.index("→ reviewer")


def test_order_phase_checks_section_precedes_reviewer_section() -> None:
    assert PHASE_END.index("\n## Phase checks\n") < PHASE_END.index("\n## Reviewer\n")


def test_order_deliver_runs_phase_verify_before_reviewer_and_land() -> None:
    flat = " ".join(DELIVER.split())
    assert flat.index("phase-verify") < flat.index("independent reviewer")
    assert flat.index("independent reviewer") < flat.index("orchestra repair plan")
    assert flat.index("orchestra repair plan") < flat.index("orchestra land --phase")


def test_order_failing_blocking_check_creates_fix_tasks_before_reviewer() -> None:
    flat = " ".join(PHASE_END.split())
    assert "Create the fix work-items before the reviewer starts" in flat


def test_order_review_brief_command_passes_the_phase() -> None:
    assert "orchestra review-brief --phase <phase-slug>" in PHASE_END
