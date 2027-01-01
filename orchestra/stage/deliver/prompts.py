"""The fixed prompt of each agent job. No job gets a skill brief."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from orchestra.conductor.briefs.render import read_section
from orchestra.config.project_config import CheckSpec
from orchestra.score.planning.phase_contract import DEVIATION_CAUSES
from orchestra.stage.deliver.evidence import BLOCKER_KINDS

_STORE_RULE = (
    "Never run `canon` or `orchestra`, except `orchestra artifact export` to retrieve "
    "pinned artifact bytes. The driver is the only store writer."
)
_BLOCKER_KIND_LIST = ", ".join(f"`{kind}`" for kind in BLOCKER_KINDS)
_BLOCKED_RULE = (
    "If the work cannot be done within the Locked Contract or the environment prevents the change "
    "itself, "
    "do not guess. Stop and reply with the line `BLOCKED {name}: <kind>: <reason>`. "
    f"Use one of these kinds: {_BLOCKER_KIND_LIST}."
)
_FINISH_RULE = (
    "Check warnings from other agents, notes and your own earlier plans against the code. Act on "
    "a warning that holds, and do not stop for one that does not. Finish the task and report "
    "minor side effects instead of stopping. A side effect is minor only when it stays inside "
    "your write root and breaks no requirement, test or job rule. A conflict with the Locked "
    "Contract, or a missing required input, tool, credential or setting, is never minor. "
    f"Neither is anything else that fits a blocker kind ({_BLOCKER_KIND_LIST}). For those, "
    "follow the `BLOCKED` rule. One exception: when only a check or a test cannot run here, finish "
    "the change, then name the command and its error in your report. The driver runs the checks "
    "after your job."
)
_SLOW_COMMAND_RULE = (
    "Keep slow commands short. Run only the affected tests, with the test runner's own parallel "
    "option (for pytest, `-n auto` when pytest-xdist is installed). Do not start several test "
    "runs at once, because other jobs can share this computer. The driver runs the full checks after your job. When you write a "
    "script to check or measure something, make it finish in about a minute, unless you need a "
    "longer run to get a reliable answer. Do not save time in a way that could damage the "
    "project or make the results less reliable."
)
_OUTCOME_SHAPE = re.compile(r"^```markdown\n(## Outcome\n.*?)^```$", re.MULTILINE | re.DOTALL)
_BASE_JOB_NAME = re.compile(r"[^\w.-]+")


@dataclass(frozen=True)
class TaskPrompt:
    task: str
    brief: str
    write_root: Path


def _join(*parts: str) -> str:
    return "\n\n".join(part.strip() for part in parts if part.strip()) + "\n"


def _rules(name: str, *extra: str) -> str:
    lines = (
        _STORE_RULE,
        "Do not commit, push or change branches. The driver commits your work.",
        *extra,
        _SLOW_COMMAND_RULE,
        _FINISH_RULE,
        _BLOCKED_RULE.format(name=name),
        "These rules override the brief. End with a short report of what you ran and its result.",
    )
    return "# Job rules\n\n" + "\n".join(f"- {line}" for line in lines)


def _finish_checks(checks: Sequence[CheckSpec]) -> tuple[str, ...]:
    if not checks:
        return ()
    commands = "".join(
        f"\n  - `{check.command}`{f' in `{check.cwd}`' if check.cwd else ''}" for check in checks
    )
    return (
        "While you work, run only the test files that you name. The driver runs the affected "
        "tests after your job. Before you finish a task, run each of these commands in its "
        "write_root, one at a time. They are the only full test suites that you run. Fix each "
        "failure that your change causes, then run that command again. Name each other failure "
        "in your report." + commands,
    )


def build_prompt(task: TaskPrompt, checks: Sequence[CheckSpec] = ()) -> str:
    return _join(
        f"# Build task `{task.task}`\n\nWork only in `{task.write_root}`.",
        _rules(task.task, *_finish_checks(checks)),
        task.brief,
    )


def batch_prompt(tasks: Sequence[TaskPrompt], checks: Sequence[CheckSpec] = ()) -> str:
    briefs = [
        f"# Task `{task.task}`\n\nwrite_root: `{task.write_root}`\n\n{task.brief.strip()}"
        for task in tasks
    ]
    return _join(
        f"# Build {len(tasks)} tasks\n\n"
        "Build each task in its own write_root. Do not mix the changes of two tasks.",
        _rules("<task>", *_finish_checks(checks)),
        *briefs,
    )


def fix_prompt(task: TaskPrompt, reasons: Sequence[str]) -> str:
    refused = "\n".join(f"- {reason}" for reason in reasons)
    return _join(
        f"# Fix task `{task.task}`\n\nWork only in `{task.write_root}`.",
        f"## Why `task land` refused the task\n\n{refused}",
        _rules(task.task),
        task.brief,
    )


def base_job_name(base: str) -> str:
    name = _BASE_JOB_NAME.sub("-", base).strip("-.")
    return name or "base"


def resolve_prompt(
    tree: Path,
    task: str,
    files: Sequence[str],
    briefs: Sequence[TaskPrompt],
    *,
    from_base: bool = False,
) -> str:
    listed = "\n".join(f"- `{path}`" for path in files)
    sides = [f"# Task `{side.task}`\n\n{side.brief.strip()}" for side in briefs]
    heading = (
        f"Resolve the merge of `{task}` into the phase branch"
        if from_base
        else f"Resolve the merge of task `{task}`"
    )
    behaviour = (
        f"Keep the agreed phase behavior and the changes from `{task}`."
        if from_base
        else "Keep the behaviour of every task."
    )
    return _join(
        f"# {heading}\n\nWork only in `{tree}`.",
        f"## Conflicted files\n\n{listed}",
        f"{behaviour} Remove every conflict marker. Do not run `git add`.",
        _rules(base_job_name(task) if from_base else task),
        *sides,
    )


def repair_prompt(lane: str, brief: str, write_root: Path) -> str:
    return _join(
        f"# Repair lane `{lane}`\n\nWork only in `{write_root}`.",
        _rules(lane),
        brief,
    )


def review_prompt(review_brief: str) -> str:
    return _join(
        read_section("reviewer-prompt"),
        "# Review brief",
        review_brief,
        "# Reply\n\nReply with the structured block of the output schema and nothing else.",
    )


def review_retry(prompt: str, error: str) -> str:
    return _join(
        prompt,
        f"## Format error of the first reply\n\n{error}",
        "Review again. Reply with the complete structured block of the output schema.",
    )


def outcome_shape() -> str:
    found = _OUTCOME_SHAPE.search(read_section("deliver"))
    if found is None:
        raise ValueError("the deliver brief has no ## Outcome shape")
    return found.group(1).strip()


def outcome_prompt(
    phase_body: str,
    *,
    base: str,
    diff_stat: str,
    exit_criteria: str,
    blocker: str,
) -> str:
    return _join(
        "# Write the Outcome of this phase\n\n"
        f"Read the diff with `git diff {base}...HEAD`. Change no file. {_STORE_RULE}",
        f"## Shape\n\n```markdown\n{outcome_shape()}\n```",
        "Start each deviation with exactly one cause tag, or write `none`.\n"
        + "\n".join(f"- `[{tag}]` means {meaning}." for tag, meaning in DEVIATION_CAUSES.items()),
        "Mark every phase `## Provides` entry once under `### Provides` using "
        "`- confirmed: <entry>` or `- broken: <entry>`. Copy the entry word for word. "
        "Write `none` when the phase provides no entries.",
        "Copy a line under `### Met exit criteria` word for word from the milestone. "
        "Write `none` when no criterion holds.",
        f"## Phase\n\n{phase_body.strip()}",
        f"## Milestone exit criteria\n\n{exit_criteria.strip() or 'none'}",
        f"## Diff stat\n\n```\n{diff_stat.strip()}\n```",
        f"## Blocker\n\nThe phase stopped before it finished: {blocker}" if blocker else "",
        "# Reply\n\nReply with the Markdown that starts at `## Outcome` and nothing else.",
    )


def outcome_correction(prompt: str, reply: str, problems: str) -> str:
    return _join(
        prompt,
        f"## Problems to correct\n\n{problems}",
        f"## First reply\n\n{reply}",
        "Reply with the complete corrected Outcome.",
    )
