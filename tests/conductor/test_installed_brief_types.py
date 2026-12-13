"""Brief sections loaded by the installed skills may invoke only live record types."""

from __future__ import annotations

import helpers as h
from skill_extraction import check_skill_text

from orchestra.conductor.briefs.render import SKILL_TABLE, read_section

DEFS = h.schema_defs()


def test_installed_skill_briefs_permit_only_live_types() -> None:
    names = {section.name for sections in SKILL_TABLE.values() for section in sections}
    violations: list[str] = []
    for name in sorted(names):
        text = read_section(name)
        for item in check_skill_text(text, DEFS):
            violations.append(f"{name}: {item}")
    assert not violations, "\n".join(violations)
