from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from orchestra.tools.git import Git
from orchestra.tuner.meta.policy import (
    compare_sections,
    has_unruled_suppression,
    is_basedpyright_baseline,
    override_config_failures,
    parse_toml,
)

_SKIP_DIRS = {".git", ".pytest_cache", ".venv", "node_modules", ".worktrees"}


def _comparison_base(root: Path) -> str:
    if os.environ.get("GITHUB_EVENT_NAME") == "pull_request":
        pr_base = os.environ.get("PR_BASE")
        if not pr_base:
            raise ValueError("Pull request base SHA is missing (PR_BASE).")
        return pr_base

    git = Git(root)
    push_base = os.environ.get("PUSH_BASE")
    if (
        push_base
        and git.attempt(
            ("merge-base", "--is-ancestor", "--", f"{push_base}^{{commit}}", "HEAD"), None
        ).returncode
        == 0
    ):
        return push_base

    result = git.attempt(("merge-base", "origin/main", "HEAD"), None)
    if result.returncode != 0 or not result.stdout.strip():
        detail = result.stderr.strip()
        raise ValueError(f"Cannot find a merge base with origin/main. {detail}".rstrip())
    return result.stdout.strip()


def _files(root: Path) -> list[Path]:
    found: list[Path] = []

    def fail(error: OSError) -> None:
        raise error

    for directory, names, files in os.walk(root, onerror=fail):
        names[:] = sorted(name for name in names if name not in _SKIP_DIRS)
        parent = Path(directory)
        found.extend(parent / name for name in sorted(files))
    return sorted(found)


def _check_override_configs(root: Path, paths: list[Path]) -> list[str]:
    failures: list[str] = []
    for path in paths:
        relative = path.relative_to(root).as_posix()
        failures.extend(
            override_config_failures(relative, lambda path=path: path.read_text(encoding="utf-8"))
        )
    return failures


def check(root: Path, base: str) -> list[str]:
    base_result = Git(root).attempt(("show", f"{base}:pyproject.toml"), None)
    if base_result.returncode != 0:
        return [f"cannot read pyproject.toml from {base}: {base_result.stderr.strip()}"]
    try:
        base_config = parse_toml(base_result.stdout)
        current_config = parse_toml((root / "pyproject.toml").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [f"cannot parse pyproject.toml: {exc}"]

    try:
        paths = _files(root)
    except OSError as exc:
        return [f"cannot scan repository files: {exc}"]

    failures = compare_sections(base_config, current_config)
    failures.extend(_check_override_configs(root, paths))
    for path in paths:
        relative = path.relative_to(root)
        if is_basedpyright_baseline(relative.as_posix()):
            failures.append(f"{relative} is not allowed")
        if path.suffix not in {".py", ".pyi"}:
            continue
        try:
            for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if has_unruled_suppression(line):
                    failures.append(f"{relative}:{line_number} has an unruled Python suppression")
        except (OSError, UnicodeDecodeError) as exc:
            failures.append(f"cannot read {relative}: {exc}")
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(description="Reject weaker Python type and lint policy.")
    parser.add_argument("--base")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    args = parser.parse_args()
    try:
        base = args.base if args.base is not None else _comparison_base(args.root)
    except ValueError as exc:
        failures = [str(exc)]
    else:
        print(f"Comparing Python policy against {base}.")
        failures = check(args.root, base)
    if failures:
        print("Python policy check failed:")
        for failure in failures:
            print(f"- {failure}")
        return 1
    print("Python type and lint policy is unchanged or stronger.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
