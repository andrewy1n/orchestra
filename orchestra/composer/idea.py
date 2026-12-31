"""Open, edit, research, answer, promote and dismiss composer ideas."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from orchestra.canon.errors import RecordShapeError, StaleWriteError, StoreError
from orchestra.canon.lifecycle import OPEN_STAGED_STATES, is_inactive
from orchestra.canon.project import Project
from orchestra.canon.record import normalize_body
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.canon.validation import ValidationError
from orchestra.composer.records import (
    AREA,
    IDEA,
    PLACEMENT,
    Idea,
    current_placements,
    home_area,
    idea_stage,
    is_retired_area,
    read_idea,
)
from orchestra.score.lookups import current_phase, current_phases
from orchestra.score.planning.artifact_records import ARTIFACT_TYPE
from orchestra.score.planning.blueprint import current_blueprint_record
from orchestra.score.planning.effort import record_effort
from orchestra.score.planning.milestone import current_milestone
from orchestra.score.planning.phase import read_phase
from orchestra.tools.errors import OrchestraError
from orchestra.tools.slug import title_slug

SECTION_ORDER = ("Problem", "Success", "Question", "Answer")
DISMISS_REASONS = ("duplicate", "done-elsewhere", "obsolete", "wont-do", "superseded")
REPLACEMENT_REASONS = ("duplicate", "superseded")
_BIG_HEADING = re.compile(r"^#{1,2}(?:\s|$)")


class IdeaError(OrchestraError):
    pass


class IdeaConflict(IdeaError):
    pass


def slugify(title: str) -> str:
    slug = title_slug(title)
    if not slug:
        raise IdeaError("title does not produce a valid subject")
    return slug


def _clean(name: str, text: str | None) -> str | None:
    if text is None:
        return None
    text = text.strip()
    if any(_BIG_HEADING.match(line) for line in text.splitlines()):
        raise IdeaError(f"{name} text must not hold a level 1 or level 2 heading")
    return text or None


def _section_lines(body: str, name: str) -> tuple[int, int] | None:
    lines = body.splitlines()
    start: int | None = None
    for number, line in enumerate(lines):
        if not line.startswith("## "):
            continue
        if start is not None:
            return start, number
        if line[3:].strip().lower() == name.lower():
            start = number
    return None if start is None else (start, len(lines))


def replace_section(body: str, name: str, text: str) -> str:
    """Set the text of one `## name` section, adding the section when it is absent."""
    lines = body.splitlines()
    found = _section_lines(body, name)
    block = [f"## {name}", "", *text.strip().splitlines(), ""]
    if found is not None:
        start, end = found
        lines[start:end] = block
        return normalize_body("\n".join(lines))
    later = SECTION_ORDER[SECTION_ORDER.index(name) + 1 :] if name in SECTION_ORDER else ()
    for heading in later:
        position = _section_lines(body, heading)
        if position is not None:
            lines[position[0] : position[0]] = block
            return normalize_body("\n".join(lines))
    return normalize_body("\n".join([*lines, "", *block]))


def remove_section(body: str, name: str) -> str:
    """Drop one `## name` section when the form clears it."""
    found = _section_lines(body, name)
    if found is None:
        return normalize_body(body)
    lines = body.splitlines()
    start, end = found
    del lines[start:end]
    return normalize_body("\n".join(lines))


def set_title_line(body: str, title: str) -> str:
    """Write or replace the `# <title>` first line, and keep the rest of the body."""
    heading = f"# {title}"
    lines = body.splitlines()
    if lines and lines[0].startswith("# "):
        lines[0] = heading
        return normalize_body("\n".join(lines))
    rest = body.strip()
    return normalize_body(heading if not rest else f"{heading}\n\n{rest}")


def _compose(title: str, sections: Mapping[str, str | None], extra: str | None) -> str:
    parts = [f"# {title}"]
    parts.extend(f"## {name}\n\n{text}" for name, text in sections.items() if text)
    if extra:
        parts.append(extra.strip())
    return "\n\n".join(parts)


def _live(project: Project, subject: str) -> Record:
    record = project.find(IDEA, subject)
    if record is None or is_inactive(record["lifecycle_state"]):
        raise IdeaError(f"no composer:idea with subject {subject!r}")
    return record


def _read(record: Record) -> Idea:
    try:
        return read_idea(record)
    except RecordShapeError as exc:
        raise IdeaError(str(exc)) from exc


def _open_idea_record(project: Project, subject: str, verb: str) -> tuple[Record, Idea]:
    record = _live(project, subject)
    idea = _read(record)
    if idea.status != "open":
        raise IdeaError(f"cannot {verb} {subject}: the idea is not open (it is {idea.status})")
    return record, idea


def _supersede(
    project: Project,
    record: Record,
    payload: JsonObject,
    body: str | None = None,
    expected_revision: str | None = None,
) -> Record:
    try:
        return project.supersede(
            record["id"],
            payload=payload,
            body=body,
            expected_revision=record["revision"]
            if expected_revision is None
            else expected_revision,
        )["record"]
    except StaleWriteError as exc:
        if expected_revision is not None:
            raise IdeaConflict("the idea has changed since the edit started") from exc
        raise IdeaError(str(exc)) from exc
    except (StoreError, ValidationError) as exc:
        raise IdeaError(str(exc)) from exc


def require_area(project: Project, area: str | None) -> None:
    if not area:
        return
    found = project.find(AREA, area)
    if found is None or is_inactive(found["lifecycle_state"]) or is_retired_area(found):
        raise IdeaError(f"unknown or retired area {area!r}")


def open_idea(
    project: Project,
    title: str,
    *,
    area: str | None = None,
    effort: str | None = None,
    source: str | None = None,
    labels: Sequence[str] = (),
    problem: str | None = None,
    success: str | None = None,
    question: str | None = None,
    body: str | None = None,
) -> Record:
    if area and effort:
        raise IdeaError("use either area or effort, not both")
    slug = slugify(title)
    if project.find(IDEA, slug) is not None:
        raise IdeaError(f"composer:idea already exists for subject {slug!r}")
    text = _compose(
        title,
        {
            "Problem": _clean("Problem", problem),
            "Success": _clean("Success", success),
            "Question": _clean("Question", question),
        },
        body,
    )
    require_area(project, area)
    payload: JsonObject = {"status": "open"}
    for name, value in (("area", area), ("effort", effort), ("source", source)):
        if value is not None:
            payload[name] = value
    if labels:
        payload["labels"] = list(labels)
    try:
        return project.create(record_type=IDEA, subject=slug, payload=payload, body=text)
    except (StoreError, ValidationError) as exc:
        raise IdeaError(str(exc)) from exc


def edit_idea(
    project: Project,
    subject: str,
    *,
    title: str,
    area: str,
    problem: str | None,
    success: str | None,
    question: str | None,
    expected_revision: str,
) -> Record:
    record, idea = _open_idea_record(project, subject, "edit")
    if record["revision"] != expected_revision:
        raise IdeaConflict("the idea has changed since the edit started")
    cleaned_title = title.strip()
    if not cleaned_title:
        raise IdeaError("title is empty")
    if any(_BIG_HEADING.match(line) for line in cleaned_title.splitlines()):
        raise IdeaError("title text must not hold a level 1 or level 2 heading")
    problem_text = _clean("Problem", problem)
    success_text = _clean("Success", success)
    question_text = _clean("Question", question)
    if idea.artifact_pins and (question_text or "") != idea.question:
        raise IdeaError("the question cannot change while the idea has pinned research")
    records = project.records()
    placements = current_placements([item for item in records if item["record_type"] == PLACEMENT])
    shown = home_area(idea, placements)
    chosen = area.strip()
    payload: JsonObject = {}
    if chosen != shown:
        require_area(project, chosen)
        payload["area"] = chosen
        if idea.effort:
            payload["effort"] = ""
    body = set_title_line(record.get("body") or "", cleaned_title)
    for name, text in (
        ("Problem", problem_text),
        ("Success", success_text),
        ("Question", question_text),
    ):
        body = replace_section(body, name, text) if text else remove_section(body, name)
    if not payload and normalize_body(body) == normalize_body(record.get("body") or ""):
        return record
    return _supersede(project, record, payload, body, expected_revision)


def research(project: Project, subject: str, revisions: Sequence[str]) -> Record:
    record, _ = _open_idea_record(project, subject, "pin research to")
    if not revisions:
        raise IdeaError("research needs at least one artifact revision")
    if len(set(revisions)) != len(revisions):
        raise IdeaError("a revision is named more than once")
    for revision in revisions:
        try:
            found = project.get(revision, ARTIFACT_TYPE)
        except StoreError as exc:
            raise IdeaError(f"{revision} is not a {ARTIFACT_TYPE} revision: {exc}") from exc
        if found["record_type"] != ARTIFACT_TYPE:
            raise IdeaError(f"{revision} is not a {ARTIFACT_TYPE} revision")
    return _supersede(project, record, {"artifact_pins": list(revisions)})


def answer(project: Project, subject: str, text: str) -> Record:
    record, idea = _open_idea_record(project, subject, "answer")
    reply = _clean("Answer", text)
    problems = [
        message
        for message, missing in (
            ("the answer is empty", reply is None),
            ("the idea has no question", not idea.question),
            ("the idea has no pinned research", not idea.artifact_pins),
        )
        if missing
    ]
    if problems or reply is None:
        raise IdeaError(f"cannot answer {subject}: " + "; ".join(problems))
    body = replace_section(record.get("body") or "", "Answer", reply)
    return _supersede(
        project, record, {"status": "dismissed", "dismissed_reason": "answered"}, body
    )


def dismiss(project: Project, subject: str, reason: str, replaced_by: str | None = None) -> Record:
    record, _ = _open_idea_record(project, subject, "dismiss")
    if reason not in DISMISS_REASONS:
        raise IdeaError(f"dismiss needs a reason: {', '.join(DISMISS_REASONS)}")
    if reason in REPLACEMENT_REASONS and not replaced_by:
        raise IdeaError(f"a reason of {reason} needs replaced_by")
    if replaced_by and reason not in REPLACEMENT_REASONS:
        raise IdeaError(f"replaced_by applies only to {' or '.join(REPLACEMENT_REASONS)}")
    payload: JsonObject = {"status": "dismissed", "dismissed_reason": reason}
    if replaced_by:
        payload["replaced_by"] = replaced_by
    return _supersede(project, record, payload)


def promotion_problems(
    records: Sequence[Record], idea: Idea, *, phase: str | None, milestone: str | None
) -> list[str]:
    """Every cause that stops the promotion, in one list. An empty list means it can go."""
    problems: list[str] = []
    stage = idea_stage(idea)
    if idea.status != "open":
        problems.append(f"the idea is not open (it is {idea.status})")
    elif stage != "ready":
        if not idea.problem:
            problems.append("Problem is missing")
        if not idea.success:
            problems.append("Success is missing")
        if idea.question and not idea.artifact_pins:
            problems.append("the question is open")
    if (phase is None) == (milestone is None):
        problems.append("name one phase or one milestone")
        return problems
    targets: list[str] = []
    if phase is not None:
        record = current_phase(phase, records)
        if record is None or is_inactive(record["lifecycle_state"]):
            problems.append(f"phase {phase} is missing or withdrawn")
        else:
            targets.append(phase)
    elif milestone is not None:
        found = current_milestone(milestone, records)
        if found is None or is_inactive(found["lifecycle_state"]):
            problems.append(f"milestone {milestone} is missing or withdrawn")
        else:
            targets.extend(_unfinished_phases(records, milestone))
    if idea.artifact_pins:
        problems.extend(
            f"phase {slug} already has a blueprint, so it cannot take pinned research"
            for slug in targets
            if current_blueprint_record(records, slug) is not None
        )
    return problems


def _unfinished_phases(records: Sequence[Record], milestone: str) -> list[str]:
    return sorted(
        slug
        for slug, record in current_phases(records).items()
        if record["lifecycle_state"] in OPEN_STAGED_STATES
        and read_phase(record).milestone == milestone
    )


def _target_effort(records: Sequence[Record], phase: str | None, milestone: str | None) -> str:
    if phase is not None:
        record = current_phase(phase, records)
        assert record is not None
        return read_phase(record).effort
    assert milestone is not None
    found = current_milestone(milestone, records)
    assert found is not None
    return record_effort(found) or ""


def promote(
    project: Project, subject: str, *, phase: str | None = None, milestone: str | None = None
) -> Record:
    record = _live(project, subject)
    idea = _read(record)
    records = project.records()
    problems = promotion_problems(records, idea, phase=phase, milestone=milestone)
    if problems:
        raise IdeaError(f"cannot promote {subject}: " + "; ".join(problems))
    payload: JsonObject = {
        "status": "promoted",
        "effort": _target_effort(records, phase, milestone),
    }
    named: dict[str, JsonValue] = {"phase": phase or "", "milestone": milestone or ""}
    for field, value in named.items():
        if value or getattr(idea, field):
            payload[field] = value
    if idea.area:
        payload["area"] = ""
    return _supersede(project, record, payload)
