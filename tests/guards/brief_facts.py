from __future__ import annotations

import argparse
import contextlib
import io
import json
import re
import sys
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import Protocol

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

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

REPO_ROOT = Path(__file__).resolve().parents[2]
SECTIONS_DIR = REPO_ROOT / "orchestra" / "conductor" / "briefs" / "sections"
SKILLS_DIR = REPO_ROOT / "skills"
EXIT_CODES = REPO_ROOT / "tests" / "guards" / "exit_codes.toml"

__all__ = [
    "EXIT_CODES",
    "REPO_ROOT",
    "SECTIONS_DIR",
    "SKILLS_DIR",
    "SKILL_TABLE",
    "STEP_TABLE",
    "ExitCase",
    "Section",
    "declaration_findings",
    "declared_exit_codes",
    "exit_case_findings",
    "section_command_findings",
    "section_declared_findings",
    "section_payload_findings",
    "skill_command_findings",
    "skill_declared_findings",
    "skill_payload_findings",
]

_SAMPLE = "placeholder-sample"
_BARE = "\x00"
_STRING_OR_PLACEHOLDER = re.compile(rf'"(?:\\.|[^"\\])*"|{PLACEHOLDER.pattern}')
_BATCH_LINE = re.compile(r'\{\s*"op"\s*:')
_EXIT_WORDING = re.compile(r"\bexits?\s+`?\d|\bnon-?zero\b", re.IGNORECASE)
_BLOCK_START = re.compile(r"\s*(?:[-*]|\d+\.)\s|#")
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


class ExitCase(Protocol):
    @property
    def name(self) -> str: ...
    @property
    def tool(self) -> str: ...
    @property
    def argv(self) -> tuple[str, ...]: ...
    @property
    def code(self) -> int: ...
    @property
    def before(self) -> tuple[tuple[str, ...], ...]: ...


def _read_declarations(declarations: Path) -> Mapping[str, object]:
    return tomllib.loads(declarations.read_text(encoding="utf-8"))


def _is_code(code: str) -> bool:
    return code.isascii() and code.isdigit()


def _is_meaning(meaning: object) -> bool:
    return isinstance(meaning, str) and bool(meaning.strip())


def declared_exit_codes(declarations: Path) -> dict[str, dict[int, str]]:
    return {
        name: {
            int(code): str(meaning)
            for code, meaning in codes.items()
            if _is_code(code) and _is_meaning(meaning)
        }
        for name, codes in _read_declarations(declarations).items()
        if isinstance(codes, dict)
    }


def _command_name(parser: argparse.ArgumentParser, words: Iterable[str]) -> str:
    path = ["orchestra"]
    for word in words:
        child = _subcommands(parser).get(word)
        if child is None:
            break
        path.append(word)
        parser = child
    return " ".join(path)


def _declaration_errors(parser: argparse.ArgumentParser, name: str, codes: object) -> Iterator[str]:
    tool, *words = name.split()
    if tool != "orchestra" or not words or _command_name(parser, words) != name:
        yield "is not an orchestra command"
    if not isinstance(codes, dict) or not codes:
        yield "declares no exit codes"
        return
    for code, meaning in codes.items():
        if not _is_code(code):
            yield f"{code!r} is not an exit code"
        elif not _is_meaning(meaning):
            yield f"exit code {code} has no meaning"


def declaration_findings(declarations: Path) -> list[str]:
    parser = build_orchestra_parser()
    return [
        f"{declarations}: {name}: {error}"
        for name, codes in _read_declarations(declarations).items()
        for error in _declaration_errors(parser, name, codes)
    ]


@dataclass(frozen=True)
class _Block:
    lines: range
    fenced: bool


def _blocks(lines: list[str]) -> Iterator[_Block]:
    start: int | None = None
    fenced = False
    for number, line in enumerate(lines, start=1):
        if line.lstrip().startswith("```"):
            if start is not None:
                yield _Block(range(start, number + fenced), fenced)
            start = None if fenced else number
            fenced = not fenced
        elif not fenced:
            if start is not None and (not line.strip() or _BLOCK_START.match(line)):
                yield _Block(range(start, number), False)
                start = None
            if start is None and line.strip():
                start = number
    if start is not None:
        yield _Block(range(start, len(lines) + 1), fenced)


def _exit_worded_commands(path: Path, extraction: Extraction) -> Iterator[tuple[int, BriefCommand]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    for previous, block in pairwise([None, *_blocks(lines)]):
        if block is None:
            continue
        text = " ".join(lines[number - 1].strip() for number in block.lines)
        if block.fenced or not _EXIT_WORDING.search(text):
            continue
        near = set(block.lines)
        if previous is not None and previous.fenced:
            near.update(previous.lines)
        for command in extraction.commands:
            if command.argv[0] == "orchestra" and command.line in near:
                yield block.lines.start, command


def _declared_findings(
    extractions: Iterable[tuple[Path, Extraction]], declarations: Path
) -> list[str]:
    declared = declared_exit_codes(declarations)
    parser = build_orchestra_parser()
    findings: list[str] = []
    for path, extraction in extractions:
        found = {
            (line, _command_name(parser, command.argv[1:]))
            for line, command in _exit_worded_commands(path, extraction)
        }
        findings.extend(
            f"{path}:{line}: {name}: has exit wording but no exit-code declaration"
            for line, name in sorted(found)
            if name != "orchestra" and name not in declared
        )
    return findings


def section_declared_findings(
    table: Mapping[str, tuple[Section, ...]], source: Path, declarations: Path
) -> list[str]:
    return _declared_findings(_section_extractions(table, source), declarations)


def skill_declared_findings(skills: Path, declarations: Path) -> list[str]:
    return _declared_findings(_skill_extractions(skills), declarations)


def _case_runs(case: ExitCase) -> Iterator[tuple[tuple[str, ...], int]]:
    yield case.argv, case.code
    for step in case.before:
        if step[0] == "exit":
            yield step[2:], int(step[1])
        elif step[0] == "retry":
            yield step[1:], 0
        elif step[0] not in ("canon", "git", "write"):
            yield step, 0


def exit_case_findings(cases: Iterable[ExitCase], declarations: Path) -> list[str]:
    declared = declared_exit_codes(declarations)
    parser = build_orchestra_parser()
    findings: list[str] = []
    for case in cases:
        if case.tool != "orchestra":
            continue
        for argv, code in _case_runs(case):
            name = _command_name(parser, argv)
            if name in declared and code not in declared[name]:
                findings.append(f"{case.name}: {name}: exit code {code} is not declared")
    return findings
