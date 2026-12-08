from __future__ import annotations

from pathlib import Path

from orchestra.conductor.briefs import render

SECTIONS = Path(render.__file__).parent / "sections"
UNFILLED_PLACEHOLDERS = (
    "<current-phase-slug>",
    "<phase-slug>",
    "<effort-slug>",
    "<focus>",
)
DANGLING_FILE_NAMES = (
    "reviewer.md",
    "ensure-store.md",
    "kinds-and-focus.md",
)


def test_no_unfilled_placeholders() -> None:
    for sections in render.SKILL_TABLE.values():
        for section in sections:
            text = (SECTIONS / f"{section.name}.md").read_text(encoding="utf-8")
            for placeholder in UNFILLED_PLACEHOLDERS:
                assert placeholder not in text, f"{section.name}: {placeholder}"


def test_no_dangling_file_pointers() -> None:
    for skill in render.SKILL_TABLE:
        text = render.render_skill_brief(skill)
        assert "references/" not in text, skill
        for filename in DANGLING_FILE_NAMES:
            assert filename not in text, f"{skill}: {filename}"
