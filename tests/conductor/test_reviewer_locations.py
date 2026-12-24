from __future__ import annotations

import re
from pathlib import Path

import pytest

from orchestra.conductor.verification.review.reviewer import (
    canonical_review,
    parse_recorded_review,
    parse_reviewer_output,
    render_reviewer_output,
    validate_reviewer_output,
)

ROOT = Path(__file__).resolve().parents[2]

INTEGRATION = """integration:
  interfaces: parser feeds routing
  assumptions: none
  invariants: parent is the single writer
  conflicts:
"""


def finding_block(
    *,
    locations: str | None = "orchestra/conductor/verification/review/reviewer.py:12",
    blocking: str = "true",
) -> str:
    lines = [
        "  - task: task-a",
        "    kind: behavior-bug",
        "    expected: the spec holds",
        "    observed: the diff differs",
        "    severity: major",
        f"    blocking: {blocking}",
        "    requirement: R1: findings name every instance",
        "    trigger: a defect appears in more than one place",
        "    consequence: a later instance is missed",
    ]
    if locations is not None:
        lines.append(f"    locations: {locations}")
    return "\n".join(lines) + "\n"


def review(verdict: str, *blocks: str) -> str:
    body = "".join(blocks) if blocks else " []\n"
    return f"verdict: {verdict}\nfindings:\n{body}{INTEGRATION}"


def test_parse_reads_one_location() -> None:
    parsed = parse_reviewer_output(review("NEEDS_WORK", finding_block()))
    assert parsed["findings"][0].get("locations") == [
        "orchestra/conductor/verification/review/reviewer.py:12"
    ]
    assert parsed["findings"][0].get("blocking") is True


def test_parse_reads_several_locations_from_one_comma_separated_line() -> None:
    locations = (
        "orchestra/conductor/verification/review/reviewer.py:12, "
        "agents/reviewer.prompt.md:109, "
        "tests/conductor/test_reviewer_locations.py:1"
    )
    parsed = parse_reviewer_output(review("NEEDS_WORK", finding_block(locations=locations)))
    assert parsed["findings"][0].get("locations") == [
        "orchestra/conductor/verification/review/reviewer.py:12",
        "agents/reviewer.prompt.md:109",
        "tests/conductor/test_reviewer_locations.py:1",
    ]


def test_validate_accepts_one_and_several_locations() -> None:
    one = validate_reviewer_output(review("NEEDS_WORK", finding_block()))
    assert one["verdict"] == "NEEDS_WORK"
    several = validate_reviewer_output(
        review(
            "NEEDS_WORK",
            finding_block(
                locations=(
                    "orchestra/conductor/verification/review/reviewer.py:12, "
                    "agents/reviewer.prompt.md:109"
                )
            ),
        )
    )
    assert several["findings"][0].get("locations") == [
        "orchestra/conductor/verification/review/reviewer.py:12",
        "agents/reviewer.prompt.md:109",
    ]


def test_a_blocking_finding_without_locations_is_demoted() -> None:
    parsed = validate_reviewer_output(review("NEEDS_WORK", finding_block(locations=None)))
    assert parsed["findings"][0].get("blocking") is False
    assert parsed["demoted"] == ["task-a:behavior-bug"]
    assert parsed["verdict"] == "PASS"


def test_a_malformed_location_is_rejected() -> None:
    with pytest.raises(ValueError, match=re.escape("foo.py")):
        validate_reviewer_output(review("NEEDS_WORK", finding_block(locations="foo.py")))
    with pytest.raises(ValueError, match=re.escape("/abs/foo.py:1")):
        validate_reviewer_output(review("NEEDS_WORK", finding_block(locations="/abs/foo.py:1")))
    with pytest.raises(ValueError, match=re.escape("foo.py:0")):
        validate_reviewer_output(review("NEEDS_WORK", finding_block(locations="foo.py:0")))
    with pytest.raises(ValueError, match=re.escape("../foo.py:1")):
        validate_reviewer_output(review("NEEDS_WORK", finding_block(locations="../foo.py:1")))


def test_rendered_reviewer_output_validates_and_parses_to_the_same_findings() -> None:
    original = validate_reviewer_output(
        review(
            "NEEDS_WORK",
            finding_block(
                locations=(
                    "orchestra/conductor/verification/review/reviewer.py:12, "
                    "agents/reviewer.prompt.md:109"
                )
            ),
        )
    )
    rendered = render_reviewer_output(original)
    validated = validate_reviewer_output(rendered)
    assert validated["findings"] == original["findings"]
    assert parse_reviewer_output(rendered)["findings"] == original["findings"]


def test_canonical_reviewer_prompt_asks_for_every_instance_under_locations() -> None:
    for name in (
        "agents/reviewer.prompt.md",
        "agents/reviewer.md",
        "orchestra/conductor/briefs/sections/reviewer-prompt.md",
    ):
        text = " ".join((ROOT / name).read_text(encoding="utf-8").split())
        assert "locations:" in text
        assert "one finding per" in text.lower()
        assert "every instance" in text.lower()


def test_an_empty_locations_line_demotes_without_reading_the_next_field() -> None:
    block = finding_block(locations="").replace("    locations: \n", "    locations:\n")
    block += "    requirement: R1\n"
    parsed = validate_reviewer_output(review("NEEDS_WORK", block))
    assert parsed["findings"][0].get("locations") == []
    assert parsed["demoted"] == ["task-a:behavior-bug"]


def test_a_stored_review_body_demotes_a_blocker_without_locations() -> None:
    text = review("NEEDS_WORK", finding_block(locations=None))
    parsed = parse_reviewer_output(text)
    assert parsed["findings"][0].get("blocking") is False


def test_a_recorded_review_with_an_unlocated_blocker_is_rejected() -> None:
    with pytest.raises(ValueError, match="task-a:behavior-bug"):
        parse_recorded_review(review("NEEDS_WORK", finding_block(locations=None)))


def test_a_canonical_review_reads_back_with_its_demoted_finding_advisory() -> None:
    _, canonical = canonical_review(review("NEEDS_WORK", finding_block(locations=None)))
    parsed = parse_recorded_review(canonical)
    assert parsed["findings"][0].get("blocking") is False
    assert parsed["verdict"] == "PASS"


def test_a_line_range_is_a_valid_location() -> None:
    parsed = validate_reviewer_output(review("NEEDS_WORK", finding_block(locations="foo.py:3-7")))
    assert parsed["findings"][0].get("locations") == ["foo.py:3-7"]
    assert parse_recorded_review(render_reviewer_output(parsed))["findings"] == parsed["findings"]


@pytest.mark.parametrize("location", ["foo.py:7-3", "foo.py:0-3", "foo.py:3-", "foo.py:3-4-5"])
def test_a_malformed_line_range_is_rejected(location: str) -> None:
    with pytest.raises(ValueError, match=re.escape(location)):
        validate_reviewer_output(review("NEEDS_WORK", finding_block(locations=location)))


@pytest.mark.parametrize("marker", ["|", ">", "|-", ">-", ""])
def test_a_multi_line_field_keeps_its_text(marker: str) -> None:
    block = finding_block().replace(
        "    observed: the diff differs\n",
        f"    observed: {marker or 'It'}\n      drops the value.\n\n      kind: is lost\n",
    )
    text = review("NEEDS_WORK", block).replace(
        "  assumptions: none\n", "  assumptions: |\n    first\n    second\n"
    )
    parsed, canonical = canonical_review(text)
    start = "" if marker else "It "
    assert parsed["findings"][0]["observed"] == f"{start}drops the value. kind: is lost"
    assert parsed["findings"][0]["kind"] == "behavior-bug"
    assert parsed["integration"]["assumptions"] == "first second"
    assert parse_recorded_review(canonical) == parsed


def test_an_empty_block_requirement_gives_no_basis() -> None:
    block = finding_block().replace(
        "requirement: R1: findings name every instance", "requirement: >"
    )
    block = block.replace("kind: behavior-bug", "kind: spec-gap")
    parsed = validate_reviewer_output(review("NEEDS_WORK", block))
    assert parsed["demoted"] == ["task-a:spec-gap"]


@pytest.mark.parametrize(
    ("written", "read"),
    [
        ('"no silent fallback"', "no silent fallback"),
        ("'no silent fallback'", "no silent fallback"),
        ('"R1" and "R2"', '"R1" and "R2"'),
        ('"R1: say \\"stop\\""', 'R1: say "stop"'),
    ],
)
def test_a_quoted_field_reads_as_its_text(written: str, read: str) -> None:
    block = finding_block().replace("R1: findings name every instance", written)
    parsed, canonical = canonical_review(review("NEEDS_WORK", block))
    assert parsed["findings"][0].get("requirement") == read
    assert parse_recorded_review(canonical) == parsed


def test_a_quoted_rule_name_keeps_a_repo_rule_blocking() -> None:
    block = finding_block().replace("R1: findings name every instance", '"no silent fallback"')
    block = block.replace("kind: behavior-bug", "kind: repo-rule")
    parsed = validate_reviewer_output(
        review("NEEDS_WORK", block), rule_names=("no silent fallback",)
    )
    assert parsed["demoted"] == []
    assert parsed["verdict"] == "NEEDS_WORK"
