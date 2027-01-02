from __future__ import annotations

import pytest

from orchestra.score.planning.phase_shape import parse_shape
from orchestra.score.planning.templates import (
    PHASE_OUTLINE,
    latest_template_version,
    phase_outline_brief,
)

TICK = chr(96)


def _body(shape: str) -> str:
    return f"## Problem\n\np\n\n## Approach\n\na\n\n{shape}\n\n## Exit criteria\n\ne\n"


VALID = (
    "## Shape\n\n"
    f"- Risk: the store stays compatible\n"
    f"- Size: 1500\n"
    f"- Files: {TICK}orchestra/score/**{TICK} {TICK}tests/score/**{TICK}"
)


def test_a_valid_shape_parses_risks_size_and_files() -> None:
    shape = parse_shape(_body(VALID), "phase")

    assert shape.present is True
    assert shape.problems == ()
    assert shape.risks == ("the store stays compatible",)
    assert shape.size == 1500
    assert shape.files == ("orchestra/score/**", "tests/score/**")


def test_an_outline_without_shape_has_no_problem() -> None:
    shape = parse_shape("## Problem\n\np\n\n## Approach\n\na\n", "phase")

    assert shape.present is False
    assert shape.problems == ()


@pytest.mark.parametrize(
    ("omit", "word"),
    [
        ("- Risk: r", "Risk"),
        ("- Size: 1200", "Size"),
        (f"- Files: {TICK}src/*.py{TICK}", "Files"),
    ],
)
def test_each_required_line_is_named_when_missing(omit: str, word: str) -> None:
    lines = [item for item in ("- Risk: r", "- Size: 1200", f"- Files: {TICK}src/*.py{TICK}")]
    body = _body("## Shape\n\n" + "\n".join(item for item in lines if item != omit))

    problems = parse_shape(body, "phase").problems

    assert any(word in problem and "missing" in problem for problem in problems)


@pytest.mark.parametrize("label", ["Size", "Files"])
def test_a_second_size_or_files_line_is_a_problem_that_names_the_line(label: str) -> None:
    second = f"- {label}: 900" if label == "Size" else f"- {label}: {TICK}docs/{TICK}"
    body = _body(f"## Shape\n\n- Risk: r\n- Size: 1200\n- Files: {TICK}src/*.py{TICK}\n{second}")

    problems = parse_shape(body, "phase").problems

    assert len(problems) == 1
    assert f"more than one {label} line" in problems[0]
    assert second in problems[0]


def test_a_second_risk_line_is_not_a_problem() -> None:
    body = _body(
        f"## Shape\n\n- Risk: first\n- Risk: second\n- Size: 1200\n- Files: {TICK}src/*.py{TICK}"
    )

    shape = parse_shape(body, "phase")

    assert shape.problems == ()
    assert shape.risks == ("first", "second")


@pytest.mark.parametrize("value", ["0", "-3", "1.5", "many", ""])
def test_a_size_that_is_not_a_positive_whole_number_is_named(value: str) -> None:
    line = f"- Size: {value}".rstrip()
    body = _body(f"## Shape\n\n- Risk: r\n{line}\n- Files: {TICK}src/*.py{TICK}")

    problems = parse_shape(body, "phase").problems

    assert len(problems) == 1
    assert line in problems[0]
    assert "positive whole number" in problems[0]


@pytest.mark.parametrize("pattern", ["/abs.py", "src//x.py", "../x.py", "src/[a].py"])
def test_a_files_pattern_that_invalid_pattern_refuses_is_named(pattern: str) -> None:
    line = f"- Files: {TICK}{pattern}{TICK}"
    body = _body(f"## Shape\n\n- Risk: r\n- Size: 1200\n{line}")

    problems = parse_shape(body, "phase").problems

    assert len(problems) == 1
    assert line in problems[0]
    assert pattern in problems[0]


@pytest.mark.parametrize(
    "line",
    [
        "- Owner: someone",
        "- Files: no backticks",
        f"- Files: {TICK}src/*.py{TICK} trailing prose",
        "- Risk:",
    ],
)
def test_an_other_line_is_one_problem_that_names_the_line(line: str) -> None:
    body = _body(f"## Shape\n\n- Risk: r\n- Size: 1200\n- Files: {TICK}src/*.py{TICK}\n{line}")

    problems = parse_shape(body, "phase").problems

    assert len(problems) == 1
    assert line in problems[0]


def test_the_phase_template_puts_optional_shape_after_approach() -> None:
    names = [heading.name for heading in PHASE_OUTLINE.headings]
    shape = next(heading for heading in PHASE_OUTLINE.headings if heading.name == "Shape")

    assert names.index("Shape") == names.index("Approach") + 1
    assert shape.schema_required is False
    assert "## Shape" in phase_outline_brief()


def test_the_phase_outline_brief_states_the_shape_rules() -> None:
    brief = phase_outline_brief()

    assert (
        "A milestone is one outcome, a phase is one proof and a work item is the context of one agent"
        in brief
    )
    assert "can run in parallel, or a risky part must be proven first" in brief
    assert "one major risk" in brief
    assert "1,000 to 3,000 changed lines" in brief
    assert "foundation phase" in brief
    assert "shared types, config and API" in brief
    assert latest_template_version() == 4
