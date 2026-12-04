from __future__ import annotations

import argparse
import contextlib
import io
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path

from orchestra.canon.cli import build_parser as build_canon_parser
from orchestra.cli import build_parser as build_orchestra_parser
from orchestra.conductor.briefs.producers import (
    PLACEHOLDER,
    BriefCommand,
    Extraction,
    extract_commands,
    section_extraction,
)
from orchestra.conductor.briefs.render import SKILL_TABLE, STEP_TABLE, Section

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
    "skill_command_findings",
]

_SAMPLE = "placeholder-sample"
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


def section_command_findings(table: Mapping[str, tuple[Section, ...]], source: Path) -> list[str]:
    sections = {section.name: (step, section) for step, found in table.items() for section in found}
    return [
        finding
        for name, (step, section) in sections.items()
        for finding in _findings(source / f"{name}.md", section_extraction(step, section, source))
    ]


def skill_command_findings(skills: Path) -> list[str]:
    return [
        finding
        for path in sorted(skills.rglob("SKILL.md"))
        for finding in _findings(
            path, extract_commands(path.read_text(encoding="utf-8"), path.parent.name)
        )
    ]
