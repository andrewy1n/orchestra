"""Read and validate phase outline contracts and Outcome entries."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from orchestra.canon.errors import StoreError
from orchestra.canon.lifecycle import OPEN_STAGED_STATES, is_inactive
from orchestra.canon.sections import body_section, body_sections
from orchestra.canon.types import Record
from orchestra.score.planning.milestone import section_entries
from orchestra.score.planning.phase import Phase, current_phase_model

DEVIATION_CAUSES = {
    "plan": "the plan was wrong or incomplete",
    "code": "the implementation differed from the plan",
    "env": "the environment prevented the planned work",
    "scope": "the agreed scope changed",
}
OUTCOME_SUBSECTIONS = ("Landed", "Deviations", "Provides", "Deferred", "Met exit criteria")

_TAG = re.compile(r"^(?:`\[([^\]]*)\]`|\[([^\]]*)\])")
_MARK = re.compile(r"^(confirmed|broken): (.+)$")
_REQUIRE = re.compile(r"^`([^`\s]+)`: (.+)$")


@dataclass(frozen=True)
class Deviation:
    cause: str
    text: str


@dataclass(frozen=True)
class ProvidesMark:
    line: str
    confirmed: bool


def parse_deviations(text: str) -> tuple[tuple[Deviation, ...], tuple[str, ...]]:
    deviations: list[Deviation] = []
    problems: list[str] = []
    for entry in section_entries(text):
        match = _TAG.match(entry)
        if match is None:
            problems.append(f"untagged deviation {entry!r}")
            continue
        cause = match.group(1) if match.group(1) is not None else match.group(2)
        if cause not in DEVIATION_CAUSES:
            problems.append(f"unknown deviation tag [{cause}] in {entry!r}")
            continue
        detail = entry[match.end() :].strip()
        if _TAG.match(detail):
            problems.append(f"multiple deviation tags in {entry!r}")
            continue
        deviations.append(Deviation(cause, detail))
    return tuple(deviations), tuple(problems)


def parse_provides(
    phase_body: str, outcome_provides: str
) -> tuple[tuple[ProvidesMark, ...], tuple[str, ...]]:
    expected = dict.fromkeys(section_entries(body_section(phase_body, "Provides")))
    marks: dict[str, ProvidesMark] = {}
    problems: list[str] = []
    for entry in section_entries(outcome_provides):
        match = _MARK.fullmatch(entry)
        if match is None:
            problems.append(f"invalid Provides mark {entry!r}")
            continue
        mark, line = match.groups()
        if line not in expected:
            problems.append(f"Provides mark matches no phase entry: {line!r}")
        elif line in marks:
            problems.append(f"Provides entry marked twice: {line!r}")
        else:
            marks[line] = ProvidesMark(line, mark == "confirmed")
    for line in expected:
        if line not in marks:
            problems.append(f"missing Provides mark for {line!r}")
    return tuple(marks[line] for line in expected if line in marks), tuple(problems)


def outline_problems(slug: str, records: Sequence[Record]) -> tuple[str, ...]:
    phase = current_phase_model(slug, records)
    if phase is None:
        raise StoreError(f"no score:phase with subject {slug!r}")
    sections = body_sections(phase.body)
    problems: list[str] = []
    for heading in ("Requires", "Provides"):
        if heading not in sections:
            if phase.milestone is not None:
                problems.append(f"phase {slug!r} is missing ## {heading}")
        elif not sections[heading].strip():
            problems.append(f"phase {slug!r} has an empty ## {heading}; write entries or none")
    for entry in section_entries(sections.get("Requires", "")):
        if problem := _requirement_problem(entry, phase, records):
            problems.append(problem)
    from orchestra.score.planning.phase_shape import parse_shape

    problems.extend(parse_shape(phase.body, slug).problems)
    return tuple(problems)


def required_phase_slugs(phase: Phase) -> tuple[str, ...]:
    """Return the named phases from an outline that has passed its check."""
    return tuple(
        dict.fromkeys(
            match[1]
            for entry in section_entries(body_section(phase.body, "Requires"))
            if (match := _REQUIRE.fullmatch(entry)) is not None
        )
    )


def _requirement_problem(entry: str, phase: Phase, records: Sequence[Record]) -> str:
    match = _REQUIRE.fullmatch(entry)
    if match is None:
        return f"malformed Requires entry {entry!r}; use `phase-slug`: <Provides entry>"
    slug, line = match.groups()
    earlier = current_phase_model(slug, records)
    if earlier is None or is_inactive(earlier.record["lifecycle_state"]):
        return f"unknown or withdrawn phase {slug!r} in Requires entry {entry!r}"
    state = earlier.record["lifecycle_state"]
    if slug == phase.subject or (
        state != "done"
        and (
            state not in OPEN_STAGED_STATES
            or earlier.effort != phase.effort
            or earlier.ordinal >= phase.ordinal
        )
    ):
        return f"phase {slug!r} is not earlier in Requires entry {entry!r}"
    provides = section_entries(body_section(earlier.body, "Provides"))
    if line not in provides:
        available = ", ".join(repr(item) for item in provides) or "none"
        return f"Requires entry {entry!r} does not match {slug!r} ## Provides: {available}"
    return ""
