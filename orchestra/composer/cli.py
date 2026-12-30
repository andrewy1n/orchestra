"""CLI wiring for `orchestra idea` and `orchestra place`."""

from __future__ import annotations

import argparse
from pathlib import Path

from orchestra.tools.command_kit import Command, CommandError


def _configure_open(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("title", help="Idea title; subject is the slugified title")
    parser.add_argument("--area", default=None, help="composer:area subject slug")
    parser.add_argument("--effort", default=None, help="score:effort subject slug")
    parser.add_argument("--source", default=None, help="Idea source text")
    parser.add_argument(
        "--label",
        action="append",
        choices=("performance", "refactor", "tooling", "security", "docs"),
        default=[],
        help="Idea label; repeat for several",
    )
    parser.add_argument("--problem", default=None, help="What is wrong or missing today")
    parser.add_argument("--success", default=None, help="What you can see or do when it is done")
    parser.add_argument("--question", default=None, help="What research must answer first")
    parser.add_argument(
        "--body-file",
        default=None,
        help="Append this file's text to the idea body below the sections",
    )


def _configure_research(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("idea", help="composer:idea subject")
    parser.add_argument(
        "--revision",
        action="append",
        required=True,
        default=[],
        help="score:artifact revision id; repeat for several. They replace the present pins",
    )


def _configure_answer(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("idea", help="composer:idea subject")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--text", default=None, help="The answer text")
    source.add_argument("--text-file", default=None, help="Read the answer text from this file")


def _configure_promote(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("idea", help="composer:idea subject")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--phase", default=None, help="score:phase subject slug")
    target.add_argument("--milestone", default=None, help="score:milestone subject slug")


def _configure_dismiss(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("idea", help="composer:idea subject")
    parser.add_argument(
        "--reason",
        required=True,
        choices=("duplicate", "done-elsewhere", "obsolete", "wont-do", "superseded"),
        help="Why the idea is closed",
    )
    parser.add_argument(
        "--replaced-by",
        default=None,
        help="composer:idea subject that replaces it; needed for duplicate and superseded",
    )


def _configure_place(place_parser: argparse.ArgumentParser) -> None:
    place_parser.add_argument("effort", help="score:effort subject slug")
    place_parser.add_argument("area", help="composer:area subject slug")


def _read_text(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise CommandError(str(exc), 1) from exc


def _run(action: str, args: argparse.Namespace) -> int:
    from orchestra.canon.errors import StoreError
    from orchestra.canon.project import StoreBindingError
    from orchestra.canon.workspace import Access, open_for_command
    from orchestra.composer import idea

    extra = _read_text(args.body_file) if getattr(args, "body_file", None) else None
    text = _read_text(args.text_file) if getattr(args, "text_file", None) else None
    if text is None:
        text = getattr(args, "text", None)
    if action == "open" and args.area and args.effort:
        raise CommandError("use either --area or --effort, not both", 2)
    project = open_for_command(Path.cwd(), Access.WRITE)
    try:
        if action == "open":
            record = idea.open_idea(
                project,
                args.title,
                area=args.area,
                effort=args.effort,
                source=args.source,
                labels=args.label,
                problem=args.problem,
                success=args.success,
                question=args.question,
                body=extra,
            )
        elif action == "research":
            record = idea.research(project, args.idea, args.revision)
        elif action == "answer":
            record = idea.answer(project, args.idea, text or "")
        elif action == "promote":
            record = idea.promote(project, args.idea, phase=args.phase, milestone=args.milestone)
        else:
            record = idea.dismiss(project, args.idea, args.reason, args.replaced_by)
    except (idea.IdeaError, StoreBindingError, StoreError) as exc:
        raise CommandError(str(exc), 1) from exc
    print(record["subject"])
    return 0


def _open(args: argparse.Namespace) -> int:
    return _run("open", args)


def _research(args: argparse.Namespace) -> int:
    return _run("research", args)


def _answer(args: argparse.Namespace) -> int:
    return _run("answer", args)


def _promote(args: argparse.Namespace) -> int:
    return _run("promote", args)


def _dismiss(args: argparse.Namespace) -> int:
    return _run("dismiss", args)


def _place(args: argparse.Namespace) -> int:
    from orchestra.canon.errors import StoreError
    from orchestra.canon.project import StoreBindingError
    from orchestra.canon.workspace import Access, open_for_command
    from orchestra.composer.placement import PlacementError, place

    project = open_for_command(Path.cwd(), Access.WRITE)
    try:
        record = place(project, args.effort, args.area)
    except (PlacementError, StoreBindingError, StoreError) as exc:
        raise CommandError(str(exc), 1) from exc
    print(record["subject"])
    return 0


def commands() -> list[Command]:
    return [
        Command(
            "idea",
            "Open, research, answer, promote and dismiss composer ideas",
            children=(
                Command(
                    "open",
                    "Open an idea from a title",
                    configure=_configure_open,
                    handle=_open,
                ),
                Command(
                    "research",
                    "Pin the research revisions that answer an idea's question",
                    configure=_configure_research,
                    handle=_research,
                ),
                Command(
                    "answer",
                    "Store the answer to an idea's question and close the idea",
                    configure=_configure_answer,
                    handle=_answer,
                ),
                Command(
                    "promote",
                    "Link a ready idea to an existing phase or milestone",
                    configure=_configure_promote,
                    handle=_promote,
                ),
                Command(
                    "dismiss",
                    "Close an open idea with a reason",
                    configure=_configure_dismiss,
                    handle=_dismiss,
                ),
            ),
        ),
        Command(
            "place",
            "Place an effort in a composer area",
            configure=_configure_place,
            handle=_place,
        ),
    ]
