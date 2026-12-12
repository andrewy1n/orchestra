"""Parsers and handlers for `orchestra workflow`."""

from __future__ import annotations

import argparse

from orchestra.tools.command_kit import Command, CommandError, emit_json


def _configure_brief(brief: argparse.ArgumentParser) -> None:
    brief.add_argument("--skill", required=True, help="Skill name")
    brief.add_argument("--json", action="store_true", help="Print one JSON object")
    brief.add_argument("--cwd", default=None, help="Directory used to resolve the store")
    brief.add_argument("--store", default=None, metavar="DIR", help="Store repo root")


def _brief(args: argparse.Namespace) -> int:
    from orchestra.conductor.briefs.render import render_skill_brief

    try:
        text = render_skill_brief(args.skill)
    except ValueError as exc:
        raise CommandError(f"{args.skill}: {exc}") from exc
    if args.json:
        emit_json({"skill": args.skill, "brief": text})
        return 0
    print(text)
    return 0


def commands() -> list[Command]:
    return [
        Command(
            "workflow",
            "Print the brief for a skill",
            children=(
                Command(
                    "brief",
                    "Print the brief for a skill",
                    configure=_configure_brief,
                    handle=_brief,
                ),
            ),
        )
    ]
