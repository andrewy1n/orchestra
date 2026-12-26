"""The text protocol for a read-only planning job."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import StrEnum, auto
from itertools import pairwise
from typing import Literal

from orchestra.canon.types import JsonObject, JsonValue
from orchestra.score.planning.work_item import work_item_slug_problem
from orchestra.tools.errors import OrchestraError

FORM = """Return only these blocks, each starting on its own line. Finish with <<< END >>>.
The optional <<< OUTLINE >>> block contains the complete phase outline.
The required <<< BLUEPRINT >>> block starts with a one-line JSON object with only
the field "domain", then the Markdown blueprint body on the following lines.
Each <<< WORK ITEM >>> block starts with a one-line JSON object with "slug",
"title", "size", "requirements", "touches", "depends_on", and optional
"profile" and "needs", then the Markdown task body on the following lines.
Supply at least one work item. Use JSON arrays for requirements, touches,
depends_on and needs.
After a review with gaps, include one <<< GAPS >>> block containing a JSON array
of objects with "number" (the one-based gap number), "status" ("corrected" or
"rejected"), and "reason" (required for a rejection). Answer every gap once and
return the complete candidate again. Omit the gap block before the review.
To stop, return only a <<< STOP >>> block containing a JSON object with
"reason" ("open-decision" or "contract-change") and "question", followed by
<<< END >>>.
"""

_MARKER = re.compile(r"^<<<.*>>>[ \t]*$", re.MULTILINE)
_ITEM_FIELDS = frozenset({"slug", "title", "size", "requirements", "touches", "depends_on"})
_LIST_FIELDS = frozenset({"requirements", "touches", "depends_on", "needs"})


class InvalidAnswer(OrchestraError, ValueError):
    pass


@dataclass(frozen=True)
class Stop:
    reason: Literal["open-decision", "contract-change"]
    question: str


@dataclass(frozen=True)
class Item:
    slug: str
    fields: JsonObject
    body: str


class GapStatus(StrEnum):
    CORRECTED = auto()
    REJECTED = auto()


@dataclass(frozen=True)
class GapAnswer:
    number: int
    status: GapStatus
    reason: str


@dataclass(frozen=True)
class Plan:
    outline: str | None
    domain: str
    blueprint: str
    items: tuple[Item, ...]
    gaps: tuple[GapAnswer, ...]


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields: dict[str, object] = {}
    for key, value in pairs:
        if key in fields:
            raise InvalidAnswer(f"duplicate field {key!r}")
        fields[key] = value
    return fields


def _json(text: str) -> JsonValue:
    try:
        return json.loads(text, object_pairs_hook=_unique_object)
    except (ValueError, RecursionError) as error:
        raise InvalidAnswer(f"invalid JSON: {error}") from error


def _object(
    value: JsonValue, required: frozenset[str], optional: frozenset[str] = frozenset()
) -> JsonObject:
    if not isinstance(value, dict):
        raise InvalidAnswer("expected a JSON object")
    fields: JsonObject = value
    if missing := required - fields.keys():
        raise InvalidAnswer(f"missing fields: {', '.join(sorted(missing))}")
    if unknown := fields.keys() - required - optional:
        raise InvalidAnswer(f"unknown fields: {', '.join(sorted(unknown))}")
    return fields


def _field(fields: JsonObject, name: str) -> str:
    value = fields[name]
    if not isinstance(value, str) or not value.strip():
        raise InvalidAnswer(f"{name} must be non-empty text")
    return value


def _body(text: str) -> tuple[JsonValue, str]:
    header, newline, body = text.partition("\n")
    if not newline or not body.strip():
        raise InvalidAnswer("missing Markdown body after the field object")
    return _json(header), body


def _item(text: str) -> Item:
    value, body = _body(text)
    fields = _object(value, _ITEM_FIELDS, frozenset({"profile", "needs"}))
    slug = _field(fields, "slug")
    for name in fields.keys() - _LIST_FIELDS:
        _field(fields, name)
    for name in fields.keys() & _LIST_FIELDS:
        entries = fields[name]
        if not isinstance(entries, list) or any(
            not isinstance(entry, str) or not entry.strip() for entry in entries
        ):
            raise InvalidAnswer(f"{name} must be a list of non-empty strings")
    if problem := work_item_slug_problem(slug):
        raise InvalidAnswer(problem)
    del fields["slug"]
    return Item(slug, fields, body)


def _gaps(text: str, count: int) -> tuple[GapAnswer, ...]:
    if not count:
        raise InvalidAnswer("gap block before review")
    value = _json(text)
    if not isinstance(value, list):
        raise InvalidAnswer("expected a JSON array of gap answers")
    answers: dict[int, GapAnswer] = {}
    for entry in value:
        fields = _object(entry, frozenset({"number", "status"}), frozenset({"reason"}))
        number = fields["number"]
        if type(number) is not int or not 1 <= number <= count:
            raise InvalidAnswer(f"unknown gap {number!r}")
        if number in answers:
            raise InvalidAnswer(f"gap {number} has two answers")
        raw_status = fields["status"]
        if not isinstance(raw_status, str) or raw_status not in (
            GapStatus.CORRECTED,
            GapStatus.REJECTED,
        ):
            raise InvalidAnswer(f"gap {number}: expected corrected or rejected")
        status = GapStatus(raw_status)
        reason = fields.get("reason", "")
        if not isinstance(reason, str) or (status is GapStatus.REJECTED and not reason.strip()):
            raise InvalidAnswer(f"gap {number}: rejection needs a reason in text")
        answers[number] = GapAnswer(number, status, reason)
    if missing := set(range(1, count + 1)) - answers.keys():
        raise InvalidAnswer(f"unanswered gaps: {', '.join(map(str, sorted(missing)))}")
    return tuple(answers[number] for number in sorted(answers))


def parse(text: str, *, gap_count: int = 0) -> Plan | Stop:
    text = text.replace("\r\n", "\n").strip("\n")
    markers = list(_MARKER.finditer(text))
    if not markers or markers[-1].group().rstrip() != "<<< END >>>":
        raise InvalidAnswer("missing <<< END >>> marker")
    if markers[0].start() or text[markers[-1].end() :]:
        raise InvalidAnswer("text outside the blocks")
    blocks: dict[str, str] = {}
    items: dict[str, Item] = {}
    for marker, following in pairwise(markers):
        name = marker.group().rstrip()
        body = text[marker.end() + 1 : following.start()]
        if name == "<<< WORK ITEM >>>":
            item = _item(body)
            if item.slug in items:
                raise InvalidAnswer(f"duplicate work item {item.slug!r}")
            items[item.slug] = item
        elif name not in {"<<< OUTLINE >>>", "<<< BLUEPRINT >>>", "<<< GAPS >>>", "<<< STOP >>>"}:
            raise InvalidAnswer(f"unknown block {name!r}")
        elif name in blocks:
            raise InvalidAnswer(f"duplicate block {name!r}")
        else:
            blocks[name] = body
    if "<<< STOP >>>" in blocks:
        if len(blocks) != 1 or items:
            raise InvalidAnswer("the stop block must stand alone")
        fields = _object(_json(blocks["<<< STOP >>>"]), frozenset({"reason", "question"}))
        reason = fields["reason"]
        if not isinstance(reason, str) or reason not in ("open-decision", "contract-change"):
            raise InvalidAnswer(f"unknown stop reason {reason!r}")
        return Stop(reason, _field(fields, "question"))
    if "<<< BLUEPRINT >>>" not in blocks or not items:
        raise InvalidAnswer("expected one blueprint and at least one work item")
    if gap_count and "<<< GAPS >>>" not in blocks:
        raise InvalidAnswer("missing gap answers")
    gaps = _gaps(blocks["<<< GAPS >>>"], gap_count) if "<<< GAPS >>>" in blocks else ()
    value, blueprint = _body(blocks["<<< BLUEPRINT >>>"])
    domain = _field(_object(value, frozenset({"domain"})), "domain")
    return Plan(blocks.get("<<< OUTLINE >>>"), domain, blueprint, tuple(items.values()), gaps)
