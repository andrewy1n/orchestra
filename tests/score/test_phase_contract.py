from __future__ import annotations

import pytest

from orchestra.score.planning.phase_contract import (
    Deviation,
    ProvidesMark,
    parse_deviations,
    parse_provides,
)


def test_deviations_read_tagged_list_items() -> None:
    tick = chr(96)
    assert parse_deviations(
        f"- {tick}[plan]{tick} A wrapped\n\n  sentence.\n- [code] Code\n- [env] Env\n- [scope] Scope"
    ) == (
        (
            Deviation("plan", "A wrapped sentence."),
            Deviation("code", "Code"),
            Deviation("env", "Env"),
            Deviation("scope", "Scope"),
        ),
        (),
    )
    assert parse_deviations("[scope] New\nscope.")[0] == (Deviation("scope", "New scope."),)


@pytest.mark.parametrize("text", ["none", "None.", "- NONE."])
def test_empty_deviation_section(text: str) -> None:
    assert parse_deviations(text) == ((), ())


def test_invalid_deviation_entries_are_quoted() -> None:
    assert parse_deviations("- No tag.\n- [typo] Unknown.") == (
        (),
        ("untagged deviation 'No tag.'", "unknown deviation tag [typo] in '[typo] Unknown.'"),
    )


def test_read_provides_marks() -> None:
    body = "## Provides\n\n- Fact one.\n- Fact two."
    assert parse_provides(body, "- confirmed: Fact\n  one.\n- broken: Fact two.") == (
        (ProvidesMark("Fact one.", True), ProvidesMark("Fact two.", False)),
        (),
    )
    assert parse_provides("## Problem\n\nExisting phase.", "none") == ((), ())


def test_invalid_provides_marks_are_quoted() -> None:
    body = "## Provides\n\n- Fact one.\n- Fact two."
    marks, problems = parse_provides(
        body, "- confirmed: Fact one.\n- broken: Fact one.\n- confirmed: Extra."
    )
    assert marks == (ProvidesMark("Fact one.", True),)
    assert problems == (
        "Provides entry marked twice: 'Fact one.'",
        "Provides mark matches no phase entry: 'Extra.'",
        "missing Provides mark for 'Fact two.'",
    )
