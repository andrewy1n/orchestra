"""Brief templates leave size and estimate_minutes blank."""

from __future__ import annotations

import re
from pathlib import Path


def test_templates_leave_size_and_estimate_blank():
    sections = Path(__file__).resolve().parents[1] / "orchestra/conductor/briefs/sections"
    filled = [
        path.name
        for path in sorted(sections.glob("*.md"))
        if re.search(
            r'"size":"(XS|S|M|L|XL)"|"estimate_minutes":\s*"?\d',
            path.read_text(encoding="utf-8"),
        )
    ]

    assert filled == []


def test_template_estimate_placeholder_is_not_a_quoted_string():
    sections = Path(__file__).resolve().parents[1] / "orchestra/conductor/briefs/sections"
    quoted = [
        path.name
        for path in sorted(sections.glob("*.md"))
        if '"estimate_minutes":"<minutes>"' in path.read_text(encoding="utf-8")
    ]

    assert quoted == []
