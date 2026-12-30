"""`orchestra levels init`: propose a starting check catalog and add it on request."""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

from orchestra.conductor.cli.options import work_dir
from orchestra.tools.command_kit import CommandError

_NEW_FILE_MODE = 0o644


def configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--cwd", default=None, help="Project root (default: cwd)")
    parser.add_argument(
        "--write", action="store_true", help="Add the proposal after a human approved it"
    )


def handle(args: argparse.Namespace) -> int:
    from orchestra.config.project_config import CONFIG_PATH
    from orchestra.tools import Git
    from orchestra.tuner.profiles.compose import CATALOG_EXISTS, compose, has_catalog
    from orchestra.tuner.profiles.contract import ProfileError
    from orchestra.tuner.profiles.discovery import discover

    root = Git(work_dir(args)).find_root()
    if root is None:
        raise CommandError("levels init needs a git repository")
    path = root / CONFIG_PATH
    try:
        existing = path.read_bytes().decode("utf-8") if path.exists() else None
        if existing is not None and has_catalog(existing):
            message = f"{CATALOG_EXISTS}; nothing to write"
            if args.write:
                raise CommandError(message, 1)
            print(message, file=sys.stderr)
            return 0
        found = discover(root)
        for skip in found.skipped:
            print(f"skipped {skip.directory or '.'}: {skip.reason}", file=sys.stderr)
        text = compose(found, existing)
        if not args.write:
            _ = sys.stdout.write(text)
            return 0
        _replace(path, text)
    except (ProfileError, OSError, UnicodeDecodeError) as error:
        raise CommandError(str(error)) from error
    print(f"wrote {path}", file=sys.stderr)
    print("Run `orchestra install` to add the commit hook.", file=sys.stderr)
    return 0


def _replace(path: Path, text: str) -> None:
    target = path.resolve()
    mode = target.stat().st_mode if target.exists() else _NEW_FILE_MODE
    descriptor, name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            _ = stream.write(text.encode("utf-8"))
        temporary.chmod(mode)
        _ = temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
