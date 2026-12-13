from __future__ import annotations

import re

from helpers import skill_text


def test_triage_create_area_option_states_the_area_rule():
    text = re.sub(r"\s+", " ", skill_text("triage-ideas"))
    create = text.find("When no area fits")
    assert create >= 0
    window = text[create : create + 700]
    assert "part of the product that a user works with" in window
    assert "engineering" in window
    assert "repo that users do not see" in window
