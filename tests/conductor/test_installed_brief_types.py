"""Brief sections loaded by the installed skills may invoke only live record types."""

from __future__ import annotations

import helpers as h
from conftest import REPO_ROOT
from skill_extraction import check_skill_text

from orchestra.conductor.briefs.render import SKILL_TABLE

BRIEF_SECTIONS = REPO_ROOT / "orchestra" / "conductor" / "briefs" / "sections"
DEFS = h.schema_defs()


def test_installed_skill_briefs_permit_only_live_types() -> None:
    names = {section.name for sections in SKILL_TABLE.values() for section in sections}
    violations: list[str] = []
    for name in sorted(names):
        text = (BRIEF_SECTIONS / f"{name}.md").read_text(encoding="utf-8")
        for item in check_skill_text(text, DEFS):
            violations.append(f"{name}.md: {item}")
    assert not violations, "\n".join(violations)
