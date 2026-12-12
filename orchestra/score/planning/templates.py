"""Heading trees for milestone, phase outline, blueprint, and phase artifact bodies.

Briefs render ``enforced_name``. A heading whose ``schema_name`` is set still
uses that name in the schema until the migration item stores the settled name.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

SUPPORTED_TEMPLATE_VERSIONS: tuple[int, ...] = (1,)
CURRENT_TEMPLATE_VERSION = 1


@dataclass(frozen=True)
class Heading:
    name: str
    children: tuple[Heading, ...] = ()
    placeholder: str = ""
    schema_required: bool = False
    schema_name: str | None = None

    def enforced_name(self) -> str:
        return self.name if self.schema_name is None else self.schema_name


@dataclass(frozen=True)
class Template:
    headings: tuple[Heading, ...]


MILESTONE = Template(
    (
        Heading(
            "Goal",
            placeholder="<what this milestone achieves>",
            schema_required=True,
            schema_name="Outcome",
        ),
        Heading(
            "Exit criteria",
            placeholder="- <criterion and how it is verified>",
            schema_required=True,
        ),
    )
)

PHASE_OUTLINE = Template(
    (
        Heading("Problem", placeholder="<what is wrong>", schema_required=True),
        Heading(
            "Approach",
            placeholder="<how this phase addresses it>",
            schema_required=True,
        ),
        Heading("Requires", placeholder="<facts from earlier phases, or none>"),
        Heading("Provides", placeholder="<facts later phases may rely on, or none>"),
        Heading(
            "Exit criteria",
            placeholder="- <criterion and how it is verified>",
            schema_required=True,
        ),
        Heading(
            "Landing",
            placeholder=(
                "- Repo: `<repo>`\n"
                "- Worktree: `<repo>/.worktrees/{phase}`\n"
                "- Branch: `phase/{phase}`\n"
                "- Base: `main`"
            ),
        ),
    )
)

BLUEPRINT = Template(
    (
        Heading(
            "Contract",
            schema_required=True,
            children=(
                Heading("Requirements", placeholder="- **R1:** <requirement>"),
                Heading(
                    "Proof intent",
                    placeholder="- R1: <test or observation that proves it>",
                ),
                Heading("Non-goals", placeholder="- <what the phase does not do>"),
            ),
        ),
        Heading(
            "Implementation Plan",
            schema_required=True,
            children=(
                Heading("Touchpoints", placeholder="- <path>"),
                Heading("Local decisions", placeholder="- <decision and reason>"),
                Heading(
                    "Risks and open questions",
                    placeholder="- <risk or question>",
                ),
            ),
        ),
        Heading("Architecture Updates", placeholder="none"),
    )
)

WORK_ITEM = Template(
    (
        Heading("Description", placeholder="<what to build>", schema_required=True),
        Heading("Approach", placeholder="<how to build it>"),
    )
)

PHASE_ARTIFACT = Template(
    (
        Heading("Decisions", placeholder="<decision>"),
        Heading("Rejected", placeholder="<alternative and why it was rejected>"),
        Heading("Design", placeholder="<how the phase is built>"),
        Heading("Open", placeholder="none"),
    )
)


def schema_section_names(template: Template) -> tuple[str, ...]:
    return tuple(
        heading.enforced_name() for heading in template.headings if heading.schema_required
    )


def parent_sections(template: Template) -> dict[str, tuple[str, ...]]:
    return {
        heading.enforced_name(): tuple(child.enforced_name() for child in heading.children)
        for heading in template.headings
        if heading.children
    }


def childless_sections(template: Template) -> tuple[str, ...]:
    return tuple(heading.enforced_name() for heading in template.headings if not heading.children)


def blueprint_at(version: int) -> Template:
    if version not in SUPPORTED_TEMPLATE_VERSIONS:
        raise ValueError(f"unknown template version {version}")
    return BLUEPRINT


def supported_template_version(value: object) -> int | None:
    if type(value) is int and value in SUPPORTED_TEMPLATE_VERSIONS:
        return value
    return None


def render_body(template: Template, *, overrides: Mapping[str, str] | None = None) -> str:
    replacements: Mapping[str, str] = {} if overrides is None else overrides
    blocks = [_render_heading(heading, 2, replacements) for heading in template.headings]
    return "\n\n".join(blocks) + "\n"


def blueprint_scaffold(*, requires: str = "") -> str:
    text = requires.strip()
    overrides = {"Local decisions": text} if text else None
    return render_body(BLUEPRINT, overrides=overrides)


def milestone_brief() -> str:
    goal = next(heading for heading in MILESTONE.headings if heading.name == "Goal")
    body = render_body(MILESTONE).rstrip("\n")
    return (
        "# Milestone template\n\n"
        f"The settled heading is `## {goal.name}`. "
        f"Schema enforcement still requires `## {goal.enforced_name()}` "
        "until the milestone migration, so write the body below.\n\n"
        f"```markdown\n{body}\n```"
    )


def phase_outline_brief() -> str:
    required = ", ".join(f"`## {name}`" for name in schema_section_names(PHASE_OUTLINE))
    optional = ", ".join(
        f"`## {heading.enforced_name()}`"
        for heading in PHASE_OUTLINE.headings
        if not heading.schema_required
    )
    body = render_body(PHASE_OUTLINE).rstrip("\n")
    return (
        "# Phase outline\n\n"
        "An editable `score:phase` body uses these headings. "
        f"Schema-required headings: {required}. "
        f"Optional headings: {optional}. "
        "Phase `## Outcome` stays the delivery result that `close` reads. "
        "It is not an outline heading.\n\n"
        f"```markdown\n{body}\n```"
    )


def phase_artifact_brief() -> str:
    body = render_body(PHASE_ARTIFACT).rstrip("\n")
    return (
        "# Phase artifact\n\n"
        "A phase with a long discussion gets "
        "`docs/plans/<milestone>/{phase}.md`. `align` writes it. "
        "The blueprint may pin that file. The body uses these headings.\n\n"
        f"```markdown\n{body}\n```"
    )


def blueprint_brief() -> str:
    blueprint = render_body(BLUEPRINT).rstrip("\n")
    work_item = render_body(WORK_ITEM).rstrip("\n")
    return (
        "# Blueprint template\n\n"
        "`plan` writes the blueprint and the work items that `deliver run` builds. "
        f"`orchestra plan scaffold` prints the version-{CURRENT_TEMPLATE_VERSION} "
        "blueprint body. It copies the phase outline's `## Requires` into "
        "`### Local decisions`. Set payload `template_version` to "
        f"{CURRENT_TEMPLATE_VERSION}.\n\n"
        "Blueprint body:\n\n"
        f"```markdown\n{blueprint}\n```\n\n"
        "Write `none` in a subsection that has nothing to say.\n\n"
        "`## Architecture Updates` is a `##` section, because `close` reads it. "
        "Its content is `none` or a JSON list. Each object has `op` "
        "(`create` or `supersede`), `type`, `subject`, `payload` and `body`. "
        "`type` is `composer:component`, `composer:interface`, "
        "`composer:architecture-decision` or `score:standing-constraint`.\n\n"
        "The payload `domain` is `ui`, `api-data`, `guard-security`, `refactor`, "
        "or `general`.\n\n"
        "Work-item body:\n\n"
        f"```markdown\n{work_item}\n```\n\n"
        "Each work item carries `requirements` and `depends_on`. `depends_on` is "
        "`[]` when the item waits for nothing. Every requirement needs at least "
        "one work item.\n\n"
        "Set `size` on each work item: `XS`, `S`, `M`, `L` or `XL`. Set `profile` "
        "(a name from `[agents.profiles]`) and `needs` (a list of capability tags) "
        "only when they apply. Never name a runner or a model."
    )


def skill_template_appendix(skill: str) -> str:
    writers = {
        "init": (milestone_brief, phase_outline_brief),
        "align": (milestone_brief, phase_outline_brief, phase_artifact_brief),
    }.get(skill)
    if writers is None:
        return ""
    return "\n\n".join(writer() for writer in writers)


def _render_heading(heading: Heading, level: int, overrides: Mapping[str, str]) -> str:
    title = heading.enforced_name()
    body = overrides.get(title, heading.placeholder).strip()
    lines = [f"{'#' * level} {title}"]
    if body:
        lines.extend(["", body])
    if heading.children:
        rendered = [_render_heading(child, level + 1, overrides) for child in heading.children]
        lines.extend(["", "\n\n".join(rendered)])
    return "\n".join(lines)
