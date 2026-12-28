from __future__ import annotations

import argparse
import sys

from dashboard.dev.errors import DashboardDevError
from dashboard.dev.prepare import current_seed, prepare_api, prepare_frontend
from dashboard.dev.preview import serve_api, serve_web
from dashboard.dev.seeds import validate_seed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Dashboard development preview")
    parser.add_argument(
        "command",
        choices=(
            "validate",
            "prepare-api",
            "prepare-web",
            "prepare-e2e",
            "prepare-deps",
            "prepare-build",
            "api",
            "web",
        ),
    )
    args = parser.parse_args(argv)
    try:
        if args.command == "validate":
            validate_seed(current_seed())
        elif args.command == "prepare-api":
            prepare_api()
        elif args.command == "prepare-web":
            validate_seed(current_seed())
            prepare_frontend(build=False)
        elif args.command == "prepare-e2e":
            prepare_frontend(build=True)
        elif args.command == "prepare-deps":
            prepare_frontend(build=False)
        elif args.command == "prepare-build":
            prepare_frontend(build=True)
        elif args.command == "api":
            serve_api()
        else:
            serve_web()
    except DashboardDevError as error:
        print(error, file=sys.stderr)
        raise SystemExit(1) from error
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
