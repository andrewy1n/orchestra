"""Subcommand dispatcher for the orchestra CLI."""

from __future__ import annotations

import argparse
import sys

from orchestra.canon import cli as canon_cli
from orchestra.stage import cli as stage_cli
from orchestra.tools import command_kit


def build_parser(argv: list[str] | None = None) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="orchestra",
        description=(
            "orchestra CLI: checks, levels, reviewer briefs, "
            "and store access through the artifact library."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub: command_kit.SubparserGroup = parser.add_subparsers(dest="command", required=True)
    selection = None
    if argv is not None:
        selection = command_kit.selected_subparsers(sub, argv)
        sub = selection
    from orchestra.composer import cli as composer_cli
    from orchestra.conductor import cli as conductor_cli
    from orchestra.config import cli as config_cli
    from orchestra.metrics import cli as metrics_cli
    from orchestra.score import cli as score_cli
    from orchestra.sessions import cli as sessions_cli
    from orchestra.tuner import cli as tuner_cli
    from orchestra.views import cli as views_cli
    from orchestra.views import status as views_status

    scan, recover = stage_cli.store_operations()
    command_kit.mount(sub, views_cli.commands())
    command_kit.mount(sub, config_cli.commands())
    command_kit.mount(sub, stage_cli.commands())
    command_kit.mount(sub, views_status.commands())
    command_kit.mount(sub, metrics_cli.commands())
    command_kit.mount(sub, tuner_cli.commands(stage_cli.verify_commands()))
    command_kit.mount(sub, sessions_cli.commands())
    conductor_commands = conductor_cli.commands(
        level_extensions=stage_cli.level_commands(),
        render_brief=views_cli.render_brief,
        architecture_context=views_cli.architecture_context,
    )
    parser.epilog = command_kit.plumbing_help(conductor_commands)
    command_kit.mount(sub, conductor_commands)
    command_kit.mount(sub, score_cli.commands(plan_extensions=stage_cli.plan_commands()))
    command_kit.mount(sub, canon_cli.commands(scan=scan, recover=recover))
    command_kit.mount(sub, composer_cli.commands())
    if selection is not None and not selection.selects_known_command:
        return build_parser()
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    served = stage_cli.serve_hook_stop(argv)
    if served is not None:
        return served
    parser = build_parser(argv)
    args, extra = parser.parse_known_args(argv)
    if extra and not getattr(args, "passthrough", False):
        parser.error(f"unrecognized arguments: {' '.join(extra)}")
    return command_kit.run(args, extra)


if __name__ == "__main__":
    sys.exit(main())
