from __future__ import annotations

import pytest

from orchestra.conductor.briefs.producers import command_producers, extract_commands
from orchestra.conductor.briefs.render import SKILL_TABLE, render_skill_brief


def _producers(text: str) -> frozenset[str]:
    produced: frozenset[str] = frozenset()
    for command in extract_commands(text, "seeded").commands:
        produced |= command_producers(command.argv)
    return produced


def _skipped(text: str) -> int:
    return extract_commands(text, "seeded").skipped


def test_canon_writes_are_producers() -> None:
    text = (
        "Run:\n\n"
        "```bash\n"
        "canon create --type conductor:assessment \\\n"
        "  --body x\n"
        "canon update --type score:continuity-question --id q\n"
        "canon supersede --type score:work-item --id w\n"
        "canon read --type tuner:finding\n"
        "```\n\n"
        "Inline `canon create --type tuner:finding --body y` works.\n"
    )

    assert _producers(text) == {
        "conductor:assessment",
        "score:continuity-question",
        "score:work-item",
        "tuner:finding",
    }


def test_orchestra_command_writes_are_producers() -> None:
    text = (
        "```bash\n"
        "orchestra task land {phase} --task t \\\n"
        "  --evidence e\n"
        "```\n\n"
        "Then `orchestra wave end p` and `orchestra verify bind`.\n"
        "Read-only: `orchestra brief x`.\n"
    )

    assert _producers(text) == {
        "conductor:execution-report",
        "score:work-item",
        "tuner:check-run",
        "tuner:evidence-binding",
    }


@pytest.mark.parametrize(
    "line",
    [
        "canon create --body x",
        "canon update --id q",
        "canon supersede --id w --type",
    ],
)
def test_unparsed_canon_write_is_counted(line: str) -> None:
    assert _skipped(f"```bash\n{line}\n```\n") == 1


def test_typed_canon_write_is_not_counted() -> None:
    assert _skipped("```bash\ncanon create --type tuner:finding --body x\n```\n") == 0


def test_canon_read_without_type_is_not_counted() -> None:
    assert _skipped("```bash\ncanon read --id q\n```\n") == 0


@pytest.mark.parametrize("skill", list(SKILL_TABLE))
def test_real_skill_brief_has_no_skipped_lines(skill: str) -> None:
    assert _skipped(render_skill_brief(skill)) == 0
