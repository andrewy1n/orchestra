"""Bridge from the ``orchestra`` CLI to the provider-matrix installer.

The installer is checkout-side, so the import is lazy: a pip-installed CLI
without ``installer/`` still serves every other subcommand.
"""

from __future__ import annotations

import sys
from argparse import Namespace
from pathlib import Path

from orchestra.tools import Git


def main(args: Namespace) -> int:
    try:
        from installer.model import InstallRequest
        from installer.runner import run
    except ModuleNotFoundError as exc:  # pragma: no cover - packaging guard
        print(
            "orchestra install: the installer package is not available "
            f"({exc}); run this command from an orchestra checkout",
            file=sys.stderr,
        )
        return 2
    request = InstallRequest(
        only=tuple(args.only or ()),
        all_providers=bool(args.all),
        scope=args.scope,
        copy=bool(args.copy),
        dry_run=bool(args.dry_run),
        uninstall=bool(args.uninstall),
        home=Path(args.home).expanduser() if args.home else None,
        list_only=bool(args.list_only),
        interactive=bool(args.interactive),
        non_interactive=bool(args.non_interactive),
    )
    code = run(request)
    if code == 0 and not (request.dry_run or request.uninstall or request.list_only):
        install_commit_hook(Path.cwd())
    return code


HOOK_BODY = """#!/bin/sh
exec orchestra levels run --trigger commit
"""


def install_commit_hook(project: Path) -> Path | None:
    git = Git(project)
    located = git.run("rev-parse", "--git-path", "hooks")
    if located.returncode != 0:
        return None
    hooks = Path(located.stdout.strip())
    hook = (project / hooks / "pre-commit").resolve()
    if hook.exists() or hook.is_symlink():
        print(f"orchestra install: skipped pre-commit hook; {hook} already exists")
        return None
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text(HOOK_BODY, encoding="utf-8")
    hook.chmod(0o755)
    print(f"orchestra install: wrote pre-commit hook {hook}")
    return hook
