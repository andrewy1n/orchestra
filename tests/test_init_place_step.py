from __future__ import annotations

import re

from conftest import REPO_ROOT

CREATE_EFFORT = "canon create --type score:effort"


def test_init_skill_runs_orchestra_place_after_creating_effort():
    text = (REPO_ROOT / "skills" / "init" / "SKILL.md").read_text()
    created = text.find(CREATE_EFFORT)
    assert created >= 0, "init skill has no step that creates the effort"
    after = text[created:]
    placed = after.find("orchestra place")
    assert placed >= 0, "init skill does not run orchestra place after creating the effort"
    window = after[max(0, placed - 300) : placed + 300]
    assert re.search(r"routing line[\s\S]{0,300}area", window), window


def test_align_reads_the_routing_line_init_uses_for_area():
    text = (REPO_ROOT / "skills" / "init" / "SKILL.md").read_text()
    assert "routing line from `align`" in text
    assert "names an area" in text
