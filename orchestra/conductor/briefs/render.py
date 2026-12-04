from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from importlib import resources
from pathlib import Path


@dataclass(frozen=True)
class BriefContext:
    step: str
    phase: str
    effort: str
    stage: str | None
    adapter: str
    weight: str
    measured_sizes: str = ""
    task_plan_preauthorized: bool = False


@dataclass(frozen=True)
class Section:
    name: str
    stage: str | None = None
    when: Callable[[BriefContext], bool] | None = None


def _github_pr(ctx: BriefContext) -> bool:
    return ctx.adapter == "github-pr"


STEP_TABLE: Mapping[str, tuple[Section, ...]] = {
    "spec": (
        Section("ensure-store"),
        Section("kinds-and-focus"),
        Section("intent-qa"),
        Section("verification-policy"),
        Section("spec-process"),
    ),
    "design": (
        Section("ensure-store"),
        Section("kinds-and-focus"),
        Section("intent-qa"),
        Section("design-process"),
    ),
    "tasks": (
        Section("ensure-store"),
        Section("kinds-and-focus"),
        Section("record-mechanics"),
        Section("verification-policy"),
        Section("planning-mechanics"),
        Section("task-shapes"),
        Section("oracle-author"),
        Section("tasks-process"),
        Section("task-plan-approval", when=lambda ctx: not ctx.task_plan_preauthorized),
        Section("task-plan-preauthorized", when=lambda ctx: ctx.task_plan_preauthorized),
    ),
    "verify": (
        Section("verification-policy"),
        Section("record-mechanics"),
        Section("retry-loop"),
        Section("phase-end"),
        Section("verify-mechanics", stage="analyze"),
        Section("assess", stage="analyze"),
        Section("close-batch", stage="analyze"),
        Section("phase-analyze", stage="analyze"),
        Section("phase-checks", stage="reviewer"),
        Section("phase-reviewer", stage="reviewer"),
        Section("reviewer-prompt", stage="reviewer"),
        Section("phase-gate", stage="gate"),
        Section("phase-proof", stage="proof"),
        Section("phase-close", stage="proof"),
    ),
    "execute": (
        Section("execute-overview"),
        Section("execute-steps"),
        Section("execute-landing"),
        Section("verification-policy"),
        Section("execute-dispatch"),
        Section("execute-evidence"),
        Section("execute-record-vs-bind"),
        Section("execute-do-not"),
        Section("record-mechanics"),
        Section("retry-loop"),
        Section("reviewer-prompt"),
    ),
    "land": (
        Section("land", stage="land"),
        Section("land-github-pr", stage="repair-ci", when=_github_pr),
        Section("retry-loop", stage="repair-ci", when=_github_pr),
        Section("phase-close", stage="close"),
        Section("close-github-pr", stage="close", when=_github_pr),
    ),
}

SKILL_TABLE: Mapping[str, tuple[Section, ...]] = {
    "init": (Section("ensure-store"), Section("kinds-and-focus")),
    "engage": (Section("kinds-and-focus"), Section("ensure-store")),
    "triage-ideas": (Section("ensure-store"), Section("kinds-and-focus")),
    "analyze-sessions": (Section("ensure-store"),),
    "verify": (
        Section("ensure-store"),
        Section("kinds-and-focus"),
        Section("record-mechanics"),
        Section("verify-mechanics"),
        Section("assess"),
        Section("close-batch"),
        Section("retry-loop"),
        Section("verification-policy"),
    ),
}


def _read(name: str, source: Path | None) -> str:
    if source is not None:
        return (source / f"{name}.md").read_text(encoding="utf-8")
    return (
        resources.files("orchestra.conductor.briefs")
        .joinpath("sections")
        .joinpath(f"{name}.md")
        .read_text(encoding="utf-8")
    )


def leading_lines_stripped(name: str, source: Path | None) -> int:
    raw = _read(name, source)
    return raw[: len(raw) - len(raw.lstrip())].count("\n")


def _selected(section: Section, ctx: BriefContext) -> bool:
    if section.stage is not None and ctx.stage is not None and section.stage != ctx.stage:
        return False
    return section.when is None or section.when(ctx)


def render_brief(
    ctx: BriefContext,
    *,
    table: Mapping[str, tuple[Section, ...]] | None = None,
    source: Path | None = None,
) -> str:
    sections = (STEP_TABLE if table is None else table).get(ctx.step, ())
    parts = [_read(s.name, source).strip() for s in sections if _selected(s, ctx)]
    text = "\n\n".join(parts)
    return (
        text.replace("{phase}", ctx.phase)
        .replace("{effort}", ctx.effort)
        .replace("{measured_sizes}", ctx.measured_sizes)
    )


def render_skill_brief(skill: str) -> str:
    sections = SKILL_TABLE.get(skill)
    if sections is None:
        raise ValueError(f"unknown skill {skill!r}; valid skills: {', '.join(SKILL_TABLE)}")
    text = "\n\n".join(_read(s.name, None).strip() for s in sections)
    return (
        text.replace("{phase}", "<phase-slug>")
        .replace("{effort}", "<effort-slug>")
        .replace(
            "{measured_sizes}",
            "Run `orchestra workflow brief <phase> tasks` to see measured minutes per size.",
        )
    )
