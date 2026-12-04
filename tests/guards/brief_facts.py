from __future__ import annotations

import argparse
import contextlib
import io
import json
import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

from orchestra.canon.cli import build_parser as build_canon_parser
from orchestra.canon.modules import discover
from orchestra.canon.schema import TypeDef, check_enums, type_defs
from orchestra.canon.types import JsonObject, JsonValue, get_list, get_object, get_string
from orchestra.cli import build_parser as build_orchestra_parser
from orchestra.conductor.briefs.producers import (
    PLACEHOLDER,
    BriefCommand,
    Extraction,
    extract_commands,
    section_extraction,
)
from orchestra.conductor.briefs.render import SKILL_TABLE, STEP_TABLE, Section
from tests.helpers import schema_defs
from tests.skill_extraction import check_invocation

REPO_ROOT = Path(__file__).resolve().parents[2]
SECTIONS_DIR = REPO_ROOT / "orchestra" / "conductor" / "briefs" / "sections"
SKILLS_DIR = REPO_ROOT / "skills"

__all__ = [
    "REPO_ROOT",
    "SECTIONS_DIR",
    "SKILLS_DIR",
    "SKILL_TABLE",
    "STEP_TABLE",
    "Section",
    "section_command_findings",
    "section_payload_findings",
    "skill_command_findings",
    "skill_payload_findings",
]

_SAMPLE = "placeholder-sample"
_BARE = "\x00"
_STRING_OR_PLACEHOLDER = re.compile(rf'"(?:\\.|[^"\\])*"|{PLACEHOLDER.pattern}')
_BATCH_LINE = re.compile(r'\{\s*"op"\s*:')
_TEXT_FORMS = frozenset({"enum", "enum_ref", "ref"})
_BUILDERS: Mapping[str, Callable[[], argparse.ArgumentParser]] = {
    "canon": build_canon_parser,
    "orchestra": build_orchestra_parser,
}


class _SampleChoices(tuple[object, ...]):
    def __contains__(self, value: object) -> bool:
        return value == _SAMPLE or super().__contains__(value)


def _sample_type(convert: Callable[[str], object]) -> Callable[[str], object]:
    def converted(value: str) -> object:
        return value if value == _SAMPLE else convert(value)

    converted.__name__ = getattr(convert, "__name__", repr(convert))
    return converted


def _subcommands(parser: argparse.ArgumentParser) -> Mapping[str, argparse.ArgumentParser]:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return action.choices
    return {}


def _accept_samples(parser: argparse.ArgumentParser) -> None:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for child in set(action.choices.values()):
                _accept_samples(child)
            continue
        if callable(action.type):
            action.type = _sample_type(action.type)
        if action.choices is not None:
            action.choices = _SampleChoices(action.choices)


def _sampling_parser(tool: str) -> argparse.ArgumentParser:
    parser = _BUILDERS[tool]()
    _accept_samples(parser)
    return parser


def _names_a_command(parser: argparse.ArgumentParser, words: tuple[str, ...]) -> bool:
    for word in words:
        child = _subcommands(parser).get(word)
        if child is None:
            return False
        parser = child
    return True


def _fillings(argv: tuple[str, ...]) -> Iterator[list[str]]:
    """Every `<a|b>` value appears in at least one filling; `<name>` becomes a sample."""
    options = [
        match.group(1).split("|") if "|" in match.group(1) else [_SAMPLE]
        for token in argv
        for match in PLACEHOLDER.finditer(token)
    ]
    first = [values[0] for values in options]
    picks = [first] + [
        [*first[:position], value, *first[position + 1 :]]
        for position, values in enumerate(options)
        for value in values[1:]
    ]
    for pick in picks:
        yield _fill(argv, iter(pick))


def _fill(argv: tuple[str, ...], values: Iterator[str]) -> list[str]:
    return [PLACEHOLDER.sub(lambda _: next(values).strip(), token) for token in argv]


def _parse_error(parser: argparse.ArgumentParser, argv: list[str]) -> str | None:
    errors = io.StringIO()
    try:
        with contextlib.redirect_stderr(errors), contextlib.redirect_stdout(io.StringIO()):
            args, extra = parser.parse_known_args(argv)
            if extra and not getattr(args, "passthrough", False):
                parser.error(f"unrecognized arguments: {' '.join(extra)}")
    except SystemExit as exit_:
        if exit_.code:
            return errors.getvalue().strip().splitlines()[-1]
    return None


def _command_error(command: BriefCommand) -> str | None:
    parser = _sampling_parser(command.argv[0])
    if not command.fenced and _names_a_command(parser, command.argv[1:]):
        return None
    for filled in _fillings(command.argv):
        error = _parse_error(parser, filled[1:])
        if error is not None:
            return error
    return None


def _findings(path: Path, extraction: Extraction) -> list[str]:
    found = [
        (command.line, f"{command.source}: cannot split the command with shell rules")
        for command in extraction.unsplit
    ]
    for command in extraction.commands:
        error = _command_error(command)
        if error is not None:
            found.append((command.line, f"{' '.join(command.argv)}: {error}"))
    return [f"{path}:{line}: {message}" for line, message in sorted(found)]


def _section_extractions(
    table: Mapping[str, tuple[Section, ...]], source: Path
) -> Iterator[tuple[Path, Extraction]]:
    sections = {section.name: (step, section) for step, found in table.items() for section in found}
    for name, (step, section) in sections.items():
        yield source / f"{name}.md", section_extraction(step, section, source)


def _skill_extractions(skills: Path) -> Iterator[tuple[Path, Extraction]]:
    for path in sorted(skills.rglob("SKILL.md")):
        yield path, extract_commands(path.read_text(encoding="utf-8"), path.parent.name)


def section_command_findings(table: Mapping[str, tuple[Section, ...]], source: Path) -> list[str]:
    return [
        finding
        for path, extraction in _section_extractions(table, source)
        for finding in _findings(path, extraction)
    ]


def skill_command_findings(skills: Path) -> list[str]:
    return [
        finding
        for path, extraction in _skill_extractions(skills)
        for finding in _findings(path, extraction)
    ]


@dataclass(frozen=True)
class _Example:
    line: int
    subcommand: str
    record_type: str | None
    payload: JsonObject


@dataclass(frozen=True)
class _Unreadable:
    line: int
    source: str


def _read_json(text: str) -> JsonValue:
    """An unquoted placeholder reads as a string that starts with `_BARE`."""

    def mark(match: re.Match[str]) -> str:
        found = match.group()
        return found if found.startswith('"') else json.dumps(_BARE + found)

    return json.loads(_STRING_OR_PLACEHOLDER.sub(mark, text))


def _flag_values(argv: tuple[str, ...], *flags: str) -> list[str]:
    values = [value for flag, value in pairwise(argv) if flag in flags]
    joined = (token.partition("=") for token in argv)
    return values + [value for flag, equals, value in joined if equals and flag in flags]


def _set_value(text: str) -> JsonValue:
    try:
        return _read_json(text)
    except ValueError:
        return text


def _command_example(command: BriefCommand) -> _Example | _Unreadable | None:
    argv = command.argv
    if argv[0] != "canon" or len(argv) < 2:
        return None
    objects = _flag_values(argv, "--payload")
    pairs = _flag_values(argv, "-p", "--payload-kv")
    if not objects and not pairs:
        return None
    payload: JsonObject = {}
    for text in objects:
        try:
            value = _read_json(text)
        except ValueError:
            value = None
        if not isinstance(value, dict):
            return _Unreadable(command.line, text)
        payload.update(value)
    for pair in pairs:
        key, equals, text = pair.partition("=")
        if not equals:
            return _Unreadable(command.line, pair)
        payload[key] = _set_value(text)
    record_type = next(iter(_flag_values(argv, "--type")), None)
    return _Example(command.line, argv[1], record_type, payload)


def _batch_example(number: int, text: str) -> _Example | _Unreadable | None:
    try:
        value = _read_json(text)
    except ValueError:
        return _Unreadable(number, text)
    if not isinstance(value, dict):
        return _Unreadable(number, text)
    if "payload" not in value:
        return None
    operation, record_type = value.get("op"), value.get("type")
    payload = value["payload"]
    if not (
        isinstance(operation, str) and isinstance(record_type, str) and isinstance(payload, dict)
    ):
        return _Unreadable(number, text)
    return _Example(number, operation, record_type, payload)


def _batch_examples(text: str) -> Iterator[_Example | _Unreadable]:
    fenced = False
    for number, line in enumerate(text.splitlines(), start=1):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        elif fenced and _BATCH_LINE.match(line.strip()):
            example = _batch_example(number, line.strip())
            if example is not None:
                yield example


@dataclass(frozen=True)
class _Schemas:
    definitions: dict[str, dict[str, object]]
    types: Mapping[str, TypeDef]
    enums: Mapping[str, Mapping[str, list[str]]]


def _canon_schemas() -> _Schemas:
    types: dict[str, TypeDef] = {}
    enums: dict[str, Mapping[str, list[str]]] = {}
    for module in discover().values():
        types.update(type_defs(module.module))
        enums[module.namespace] = check_enums(module.module.get("enums", {}), module.source)
    return _Schemas(schema_defs(), types, enums)


def _allowed_values(form: JsonObject, enums: Mapping[str, list[str]]) -> list[str] | None:
    name = get_string(form, "enum_ref")
    if name is not None:
        return enums[name]
    values = get_list(form, "enum")
    return None if values is None else [value for value in values if isinstance(value, str)]


def _strings(value: JsonValue) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _wrong_choices(
    form: JsonObject, value: JsonValue, enums: Mapping[str, list[str]]
) -> Iterator[str]:
    item = get_object(form, "list") or form
    allowed = _allowed_values(item, enums)
    if allowed is None:
        return
    for text in _strings(value):
        for match in PLACEHOLDER.finditer(text):
            listed = [choice.strip() for choice in match.group(1).split("|")]
            if len(listed) > 1 and sorted(listed) != sorted(allowed):
                yield f"choice placeholder {match.group()} must list <{'|'.join(allowed)}>"


def _quoted_non_text(form: JsonObject, value: JsonValue) -> Iterator[str]:
    if isinstance(value, list):
        item = get_object(form, "list") or form
        for element in value:
            yield from _quoted_non_text(item, element)
    elif isinstance(value, str) and not value.startswith(_BARE) and PLACEHOLDER.search(value):
        if not (get_string(form, "type") == "string" or _TEXT_FORMS & form.keys()):
            yield f'quoted placeholder "{value}" stands for a field that is not text'


def _example_errors(example: _Example, schemas: _Schemas) -> Iterator[str]:
    yield from check_invocation(
        {
            "subcommand": example.subcommand,
            "type": example.record_type,
            "transition": None,
            "rels": [],
            "payload": example.payload,
        },
        schemas.definitions,
    )
    definition = schemas.types.get(example.record_type or "")
    if definition is None:
        return
    enums = schemas.enums[definition.namespace]
    for name, value in example.payload.items():
        form = definition.fields.get(name)
        if form is None:
            continue
        for error in (*_wrong_choices(form, value, enums), *_quoted_non_text(form, value)):
            yield f"{definition.record_type}.{name}: {error}"


def _payload_findings(path: Path, extraction: Extraction, schemas: _Schemas) -> list[str]:
    examples = [
        *(_command_example(command) for command in extraction.commands),
        *_batch_examples(path.read_text(encoding="utf-8")),
    ]
    found: list[tuple[int, str]] = []
    for example in examples:
        if isinstance(example, _Unreadable):
            found.append((example.line, f"cannot read the payload: {example.source}"))
        elif example is not None:
            found.extend((example.line, error) for error in _example_errors(example, schemas))
    return [f"{path}:{line}: {message}" for line, message in sorted(found)]


def section_payload_findings(table: Mapping[str, tuple[Section, ...]], source: Path) -> list[str]:
    schemas = _canon_schemas()
    return [
        finding
        for path, extraction in _section_extractions(table, source)
        for finding in _payload_findings(path, extraction, schemas)
    ]


def skill_payload_findings(skills: Path) -> list[str]:
    schemas = _canon_schemas()
    return [
        finding
        for path, extraction in _skill_extractions(skills)
        for finding in _payload_findings(path, extraction, schemas)
    ]
