from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from orchestra.score.planning.templates import blueprint_brief, skill_template_appendix


@dataclass(frozen=True)
class Section:
    name: str


SKILL_TABLE: Mapping[str, tuple[Section, ...]] = {
    "init": (Section("ensure-store"), Section("kinds-and-focus")),
    "triage-ideas": (Section("ensure-store"), Section("kinds-and-focus")),
    "analyze-sessions": (Section("ensure-store"),),
    "align": (
        Section("ensure-store"),
        Section("kinds-and-focus"),
        Section("align"),
    ),
    "plan": (
        Section("ensure-store"),
        Section("kinds-and-focus"),
        Section("plan"),
        Section("blueprint-template"),
    ),
    "deliver": (
        Section("ensure-store"),
        Section("kinds-and-focus"),
        Section("deliver"),
        Section("reviewer-prompt"),
    ),
    "close": (
        Section("ensure-store"),
        Section("kinds-and-focus"),
        Section("close"),
    ),
}


def _section_text(name: str, source: Path | None) -> str:
    if source is None or name == "blueprint-template":
        return read_section(name)
    return (source / f"{name}.md").read_text(encoding="utf-8")


def read_section(name: str) -> str:
    if name == "blueprint-template":
        return blueprint_brief()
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
    parts = [_section_text(section.name, source).strip() for section in sections]
    text = "\n\n".join(parts)
    appendix = skill_template_appendix(skill)
    if appendix:
        text = f"{text}\n\n{appendix}"
    return text.replace("{phase}", "<phase-slug>").replace("{effort}", "<effort-slug>")
