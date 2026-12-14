from __future__ import annotations

from orchestra.conductor.briefs.render import read_section, render_skill_brief

PROMPT_MARKER = (
    "You are the orchestra phase-end reviewer. You grade the phase against its\n"
    "stated intent, not against the builder's self-reports."
)
FALLBACK_INSTRUCTION = (
    "Use the `reviewer` subagent when the host provides one. "
    "Otherwise give the prompt below to a general read-only subagent."
)


def _flat(text: str) -> str:
    return " ".join(text.split())


def test_reviewer_fallback_brief_contains_reviewer_prompt() -> None:
    assert _flat(PROMPT_MARKER) in _flat(read_section("reviewer-prompt"))
    assert _flat(PROMPT_MARKER) not in _flat(render_skill_brief("deliver"))


def test_reviewer_fallback_brief_contains_fallback_instruction() -> None:
    brief = _flat(render_skill_brief("deliver"))
    assert _flat(FALLBACK_INSTRUCTION) not in brief
    assert _flat(FALLBACK_INSTRUCTION) in _flat(read_section("reviewer-prompt"))
