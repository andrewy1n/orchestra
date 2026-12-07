from __future__ import annotations

import runpy
from pathlib import Path

from orchestra.conductor.landing.landing import repair_branch

HOOK = Path(__file__).resolve().parents[2] / ".claude" / "hooks" / "gate_file_guard.py"


def test_gate_file_guard_accepts_the_repair_branch_name() -> None:
    pattern = runpy.run_path(str(HOOK))["BRANCH"]

    assert pattern.fullmatch(repair_branch("stripe", 1, "lane-1"))
