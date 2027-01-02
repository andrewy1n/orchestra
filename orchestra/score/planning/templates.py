"""Heading trees for milestone, phase outline, blueprint, and phase artifact bodies."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

MILESTONE_GOAL = "Goal"
ARCHITECTURE_SECTION = "Architecture Updates"
WORK_ITEM_APPROACH = "Approach"


@dataclass(frozen=True)
class Heading:
    name: str
    children: tuple[Heading, ...] = ()
    placeholder: str = ""
    schema_required: bool = False


@dataclass(frozen=True)
class Template:
    headings: tuple[Heading, ...]


MILESTONE = Template(
    (
        Heading(
            MILESTONE_GOAL,
            placeholder="<what this milestone achieves>",
            schema_required=True,
        ),
        Heading("Settled decisions", placeholder="- <decision that guides the phases>"),
        Heading("Non-goals", placeholder="- <work outside this milestone>"),
        Heading("Phases", placeholder="- `<phase-slug>`"),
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
        Heading(
            "Shape",
            placeholder="- Risk: <one major risk>\n- Size: <changed lines>\n- Files: `<touch pattern>`",
        ),
        Heading(
            "Requires",
            placeholder="- `<phase-slug>`: <exact Provides entry, or write none for the section>",
        ),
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
        Heading(ARCHITECTURE_SECTION, placeholder="none"),
    )
)

BLUEPRINT_V2 = Template(
    (
        Heading(
            "Contract",
            schema_required=True,
            children=(
                Heading(
                    "Requirements",
                    placeholder=(
                        "- **R1:** <requirement>\n"
                        "  - Pre: <precondition, or none>\n"
                        "  - Post: <postcondition>\n"
                        "  - On-violation: <failure behavior, or none>"
                    ),
                ),
                Heading(
                    "Proof intent",
                    placeholder=(
                        "- R1: <proof summary>\n"
                        "  - Post: <test file matching [verification] test_paths (optional"
                        " ::node), check ID from [checks], or command whose program a check"
                        " uses>\n"
                        "  - On-violation: <test file matching [verification] test_paths"
                        " (optional ::node), check ID from [checks], or command whose program a"
                        " check uses if failure behavior applies>"
                    ),
                ),
                Heading("Non-goals", placeholder="- <what the phase does not do>"),
            ),
        ),
        Heading(
            "Implementation Plan",
            schema_required=True,
            children=(
                Heading("Touchpoints", placeholder="- edit `<existing path>`\n- new `<new path>`"),
                Heading("Dependents", placeholder="- <dependent path or guard, or none>"),
                Heading("Local decisions", placeholder="- <decision and reason>"),
                Heading("Risks", placeholder="- <risk, or none>"),
                Heading("Open questions", placeholder="none"),
            ),
        ),
        Heading(ARCHITECTURE_SECTION, placeholder="none"),
    )
)

BLUEPRINT_V3 = Template(
    (
        Heading(
            "Contract",
            schema_required=True,
            children=(
                Heading(
                    "Requirements",
                    placeholder=(
                        "- **R1:** <requirement>\n"
                        "  - Pre: <precondition, or none>\n"
                        "  - Post: <postcondition>\n"
                        "  - On-violation: <failure behavior, or none>"
                    ),
                ),
                Heading(
                    "Proof intent",
                    placeholder=(
                        "- R1: <proof summary>\n"
                        "  - Post: <test file matching [verification] test_paths (optional"
                        " ::node), check ID from [checks], or command whose program a check"
                        " uses>\n"
                        "  - On-violation: <test file matching [verification] test_paths"
                        " (optional ::node), check ID from [checks], or command whose program a"
                        " check uses if failure behavior applies>"
                    ),
                ),
                Heading(
                    "Demonstrations",
                    placeholder=(
                        "none, or:\n"
                        "- Probe: `path/to/probe.py`\n"
                        "- `scenario-id`: <observed result>\n"
                        "- UI `scenario-id`: <visible screen change>\n"
                        "- UI new `scenario-id`: <new screen>"
                    ),
                ),
                Heading("Non-goals", placeholder="- <what the phase does not do>"),
            ),
        ),
        Heading(
            "Implementation Plan",
            schema_required=True,
            children=(
                Heading("Touchpoints", placeholder="- edit `<existing path>`\n- new `<new path>`"),
                Heading("Dependents", placeholder="- <dependent path or guard, or none>"),
                Heading("Local decisions", placeholder="- <decision and reason>"),
                Heading("Risks", placeholder="- <risk, or none>"),
                Heading("Open questions", placeholder="none"),
            ),
        ),
        Heading(ARCHITECTURE_SECTION, placeholder="none"),
    )
)

BLUEPRINT_V4 = Template(
    (
        Heading(
            "Contract",
            schema_required=True,
            children=(
                Heading(
                    "Requirements",
                    placeholder=(
                        "- **R1:** <requirement>\n"
                        "  - Pre: <precondition, or none>\n"
                        "  - Post: <postcondition>\n"
                        "  - On-violation: <failure behavior, or none>"
                    ),
                ),
                Heading(
                    "Proof intent",
                    placeholder=(
                        "- R1: <proof summary>\n"
                        "  - Post: <test file matching [verification] test_paths (optional"
                        " ::node), check ID from [checks], or command whose program a check"
                        " uses>\n"
                        "  - On-violation: <test file matching [verification] test_paths"
                        " (optional ::node), check ID from [checks], or command whose program a"
                        " check uses if failure behavior applies>"
                    ),
                ),
                Heading(
                    "Demonstrations",
                    placeholder=(
                        "none, or:\n"
                        "- Probe: `path/to/probe.py`\n"
                        "- `scenario-id`: <observed result>\n"
                        "- UI `scenario-id`: <visible screen change>\n"
                        "- UI new `scenario-id`: <new screen>"
                    ),
                ),
                Heading(
                    "States and failures",
                    placeholder=(
                        "none, a list of failures, or Markdown tables whose risky cells start"
                        " with [risk] and each name their own proof"
                    ),
                ),
                Heading("Non-goals", placeholder="- <what the phase does not do>"),
            ),
        ),
        Heading(
            "Implementation Plan",
            schema_required=True,
            children=(
                Heading("Touchpoints", placeholder="- edit `<existing path>`\n- new `<new path>`"),
                Heading("Dependents", placeholder="- <dependent path or guard, or none>"),
                Heading("Local decisions", placeholder="- <decision and reason>"),
                Heading("Risks", placeholder="- <risk, or none>"),
                Heading("Open questions", placeholder="none"),
            ),
        ),
        Heading(ARCHITECTURE_SECTION, placeholder="none"),
    )
)

_BLUEPRINT_TEMPLATES = {1: BLUEPRINT, 2: BLUEPRINT_V2, 3: BLUEPRINT_V3, 4: BLUEPRINT_V4}


WORK_ITEM = Template(
    (
        Heading("Description", placeholder="<what to build>", schema_required=True),
        Heading(WORK_ITEM_APPROACH, placeholder="<decisions and constraints, not a list of edits>"),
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
    return tuple(heading.name for heading in template.headings if heading.schema_required)


def parent_sections(template: Template) -> dict[str, tuple[str, ...]]:
    return {
        heading.name: tuple(child.name for child in heading.children)
        for heading in template.headings
        if heading.children
    }


def childless_sections(template: Template) -> tuple[str, ...]:
    return tuple(heading.name for heading in template.headings if not heading.children)


def latest_template_version() -> int:
    return max(_BLUEPRINT_TEMPLATES)


def blueprint_at(version: int) -> Template:
    template = _BLUEPRINT_TEMPLATES.get(version)
    if template is None:
        raise ValueError(f"unknown template version {version}")
    return template


def supported_template_version(value: object) -> int | None:
    if type(value) is int and value in _BLUEPRINT_TEMPLATES:
        return value
    return None


def render_body(template: Template, *, overrides: Mapping[str, str] | None = None) -> str:
    replacements: Mapping[str, str] = {} if overrides is None else overrides
    blocks = [_render_heading(heading, 2, replacements) for heading in template.headings]
    return "\n\n".join(blocks) + "\n"


def blueprint_scaffold(*, requires: str = "", version: int | None = None) -> str:
    text = requires.strip()
    overrides = {"Local decisions": text} if text else None
    selected = latest_template_version() if version is None else version
    return render_body(blueprint_at(selected), overrides=overrides)


def milestone_brief() -> str:
    body = render_body(MILESTONE).rstrip("\n")
    return f"# Milestone template\n\n```markdown\n{body}\n```"


def phase_outline_brief() -> str:
    required = ", ".join(f"`## {name}`" for name in schema_section_names(PHASE_OUTLINE))
    optional = ", ".join(
        f"`## {heading.name}`" for heading in PHASE_OUTLINE.headings if not heading.schema_required
    )
    body = render_body(PHASE_OUTLINE).rstrip("\n")
    return (
        "# Phase outline\n\n"
        "An editable `score:phase` body uses these headings. "
        f"Schema-required headings: {required}. "
        f"Optional headings: {optional}. "
        "Phase `## Outcome` stays the delivery result that `close` reads. "
        "It is not an outline heading.\n\n"
        "A milestone is one outcome, a phase is one proof and a work item is the "
        "context of one agent. Split work into phases only for two reasons: the parts "
        "can run in parallel, or a risky part must be proven first. Parts can run in "
        "parallel when they share no files and no undecided design. Keep other work in "
        "one phase, because each extra phase in a row repeats the verification cost. "
        "Give each phase one major risk. Target 1,000 to 3,000 changed lines per phase. "
        "A size outside the target is a sign to check the split, not a reason to split. Start "
        "a milestone with a foundation phase when later phases need shared types, "
        "config and API.\n\n"
        "Write the optional `## Shape` section after `## Approach` with one or more "
        "`- Risk: <text>` lines, one `- Size: <changed lines>` line with a positive "
        "whole number, and one `- Files:` line with one or more backticked touch "
        "patterns. The target Size is 1,000 to 3,000 changed lines.\n\n"
        f"```markdown\n{body}\n```"
    )


def phase_artifact_brief() -> str:
    body = render_body(PHASE_ARTIFACT).rstrip("\n")
    return (
        "# Phase artifact\n\n"
        "A phase with a long discussion publishes a `score:artifact` "
        "whose body uses these headings. The authorized parent runs "
        "`orchestra artifact publish`. The blueprint pins the revision ID.\n\n"
        f"```markdown\n{body}\n```"
    )


def blueprint_brief() -> str:
    latest = latest_template_version()
    blueprint = render_body(blueprint_at(latest)).rstrip("\n")
    work_item = render_body(WORK_ITEM).rstrip("\n")
    return (
        "# Blueprint template\n\n"
        "`plan` writes the blueprint and the work items that `deliver run` builds. "
        f"`orchestra plan scaffold` prints the blueprint body and copies the phase "
        "outline's `## Requires` into `### Local decisions`. For a first plan, "
        f"set payload `template_version` to the latest supported version ({latest}). "
        "Keep the active blueprint's version for a narrow replan. Use "
        "`--full-replan` to scaffold the latest version when the user asks to move versions.\n\n"
        "Blueprint body:\n\n"
        f"```markdown\n{blueprint}\n```\n\n"
        "For version 2, nest `Pre`, `Post` and `On-violation` under each "
        "requirement ID in `### Requirements`. Use `none` for a precondition or failure "
        "behavior that does not apply. In `### Proof intent`, nest `Post` and "
        "`On-violation` proof lines under the matching ID. Each proof names a test file "
        "matching `[verification] test_paths` (default `tests/**/*.py`, optionally "
        "with `::node`), a check ID from `[checks]`, or a backticked command whose "
        "program a configured check uses. The `On-violation` proof is optional when the "
        "requirement says `On-violation: none`.\n\n"
        "Version 3 requires `### Demonstrations` inside `## Contract`. Write `none` when "
        "the phase shows nothing to observe. When `[review.tour]` is configured and a "
        "touchpoint matches the scope of `review.visual.check`, write 1 to 6 lines "
        "``- UI `scenario-id`: Description`` (add `new` after `UI` for a screen that does "
        "not exist at the merge base) or a single line `none: <reason>`. UI lines need "
        "`[review.tour]`. For a probe, write one line "
        "`` - Probe: `path/to/probe.py` `` and 1 to 20 lines of the form "
        "``- `scenario-id`: Description``. Use unique lowercase scenario IDs matching "
        "`^[a-z0-9][a-z0-9_-]*$`. The probe path must be listed in Touchpoints or exist "
        "at the merge base.\n\n"
        "Version 4 requires `### States and failures` inside `## Contract`. Write `none`, "
        "a list of failures, or one or more Markdown tables with an optional list. Each "
        "table has at least two columns, a separator row, at least one state row, the "
        "same number of cells in every row and no empty cell. A risky cell starts with "
        "`[risk]`. Each risky cell names its own proof, inside that cell, in a form "
        "that `### Proof intent` accepts. Each table has at least one risky cell. A fenced block is "
        "ignored. Write a state table when the phase must handle a state that changes "
        "more than once or a failure path. A risky cell is a cell for an interrupted, "
        "cancelled, retried, resumed, stale or invalid state that the phase must "
        "handle. Ask which callers see a new error and whether the phase adds an entry "
        "to a protected guard list.\n\n"
        "`plan` cannot add or change the phase outline's `## Shape` section. Keep a "
        "shape warning with a line ``- Keep `<id>`: <reason>`` in `### Local decisions`, "
        "for example ``- Keep `several-risks`: both failures are one risk``.\n\n"
        "In `### Touchpoints`, use `edit` for an existing path and `new` for a new path. "
        "Put each repo-relative path in backticks. In `### Dependents`, name the paths and "
        "guards the phase must keep working, or write `none`. Resolve all open questions "
        "before writing the blueprint and put `none` in `### Open questions`. "
        "Write `none` in other subsections that have nothing to say.\n\n"
        "`## Architecture Updates` is a `##` section, because `close` reads it. "
        "Its content is `none` or a JSON list. Each object has `op` "
        "(`create` or `supersede`), `type`, `subject`, `payload` and `body`. "
        "`type` is `composer:component`, `composer:interface`, "
        "`composer:architecture-decision` or `score:standing-constraint`.\n\n"
        "The payload `domain` is `ui`, `api-data`, `guard-security`, `refactor`, "
        "or `general`.\n\n"
        "Work-item body:\n\n"
        f"```markdown\n{work_item}\n```\n\n"
        "Start with one work item for the whole phase. Each extra item adds an agent "
        "without the earlier context and another landing. Split only when:\n\n"
        "- one agent cannot finish the work in one run;\n"
        "- the parts share no files or undecided design, and each build takes longer "
        "than a landing;\n"
        "- the parts need different profiles or capabilities; or\n"
        "- later work depends on a risky part that must be proven first.\n\n"
        "Do not split by requirement, layer, tests or docs. Keep parts that share a "
        "design decision together. Split where the interface is already settled. For each "
        "split, write the reason in `### Local decisions`.\n\n"
        "Each work item carries `requirements` and `depends_on`. `depends_on` is "
        "`[]` when the item waits for nothing. Every requirement needs at least "
        "one work item.\n\n"
        "For version 2, each work item lists the paths it will change in `touches`, "
        "using paths from `### Touchpoints`. Write a directory touchpoint such as "
        "`src/pkg/` as `src/pkg/**`. When two items have overlapping paths, "
        "order them with `depends_on`.\n\n"
        "Set `size` on each work item: `XS`, `S`, `M`, `L` or `XL`. Set `profile` "
        "(a name from `[agents.profiles]`) and `needs` (a list of capability tags) "
        "only when they apply. Never name a runner or a model."
    )


def skill_template_appendix(skill: str) -> str:
    writers = {
        "init": (milestone_brief, phase_outline_brief),
        "align": (milestone_brief, phase_outline_brief, phase_artifact_brief),
        "plan": (phase_outline_brief,),
    }.get(skill)
    if writers is None:
        return ""
    return "\n\n".join(writer() for writer in writers)


def _render_heading(heading: Heading, level: int, overrides: Mapping[str, str]) -> str:
    title = heading.name
    body = overrides.get(title, heading.placeholder).strip()
    lines = [f"{'#' * level} {title}"]
    if body:
        lines.extend(["", body])
    if heading.children:
        rendered = [_render_heading(child, level + 1, overrides) for child in heading.children]
        lines.extend(["", "\n\n".join(rendered)])
    return "\n".join(lines)
