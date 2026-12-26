from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from orchestra.score.planning.templates import blueprint_brief, skill_template_appendix

_BLUEPRINT_TEMPLATE = "blueprint-template"
BLUEPRINT_TEMPLATE_SOURCE = Path("orchestra/score/planning/templates.py")


@dataclass(frozen=True)
class Section:
    name: str

    @property
    def source_path(self) -> Path:
        if self.name == _BLUEPRINT_TEMPLATE:
            return BLUEPRINT_TEMPLATE_SOURCE
        return Path("orchestra/conductor/briefs/sections") / f"{self.name}.md"


SKILL_TABLE: Mapping[str, tuple[Section, ...]] = {
    "init": (Section("ensure-store"), Section("kinds-and-focus")),
    "triage-ideas": (Section("ensure-store"), Section("kinds-and-focus")),
    "analyze-sessions": (Section("ensure-store"),),
    "maintain": (Section("ensure-store"), Section("kinds-and-focus")),
    "align": (
        Section("ensure-store"),
        Section("kinds-and-focus"),
        Section("align"),
    ),
    "plan": (
        Section("ensure-store"),
        Section("kinds-and-focus"),
        Section("plan"),
        Section(_BLUEPRINT_TEMPLATE),
    ),
    "deliver": (
        Section("ensure-store"),
        Section("kinds-and-focus"),
        Section("deliver"),
    ),
    "close": (
        Section("ensure-store"),
        Section("kinds-and-focus"),
        Section("close"),
    ),
}


def read_section(name: str, source: Path | None = None) -> str:
    if name == _BLUEPRINT_TEMPLATE:
        return blueprint_brief()
    if source is not None:
        return (source / f"{name}.md").read_text(encoding="utf-8")
    return (
        resources.files("orchestra.conductor.briefs")
        .joinpath("sections")
        .joinpath(f"{name}.md")
        .read_text(encoding="utf-8")
    )


def render_skill_brief(
    skill: str,
    table: Mapping[str, tuple[Section, ...]] | None = None,
    source: Path | None = None,
) -> str:
    mapping = SKILL_TABLE if table is None else table
    sections = mapping.get(skill)
    if sections is None:
        raise ValueError(f"unknown skill {skill!r}; valid skills: {', '.join(mapping)}")
    parts = [read_section(section.name, source).strip() for section in sections]
    text = "\n\n".join(parts)
    appendix = skill_template_appendix(skill)
    if appendix:
        text = f"{text}\n\n{appendix}"
    return text.replace("{phase}", "<phase-slug>").replace("{effort}", "<effort-slug>")
