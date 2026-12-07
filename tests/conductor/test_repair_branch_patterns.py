from __future__ import annotations

import runpy
from pathlib import Path

import pytest

from orchestra.conductor.landing.landing import repair_branch

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("guard", [".claude/hooks/gate_file_guard.py", ".githooks/pre-commit"])
def test_gate_guard_accepts_the_repair_branch_name(guard: str) -> None:
    pattern = runpy.run_path(str(ROOT / guard))["BRANCH"]

    assert pattern.fullmatch(repair_branch("stripe", 1, "lane-1"))
