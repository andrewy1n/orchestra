from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import sys
from collections.abc import Callable
from pathlib import Path

from orchestra import cli as orchestra_cli
from orchestra.canon import cli as canon_cli

_REPO_ROOT = Path(__file__).resolve().parents[2]
# Orchestra help goldens are expected output, not data the product loads. They live
# outside `tests/` so editing one does not select the test-impacted full suite.
_ORCHESTRA_GOLDEN_DIR = _REPO_ROOT / "fixtures" / "cli_golden"
_CANON_GOLDEN_DIR = _REPO_ROOT / "tests" / "fixtures" / "cli_golden"
COLUMNS = "80"

Entry = dict[str, object]


def leaf_paths(parser: argparse.ArgumentParser) -> list[tuple[str, ...]]:
    found: list[tuple[str, ...]] = []

    def walk(node: argparse.ArgumentParser, path: tuple[str, ...]) -> None:
        groups = [a for a in node._actions if isinstance(a, argparse._SubParsersAction)]
        if not groups:
            found.append(path)
            return
        for group in groups:
            for name, child in group.choices.items():
                walk(child, (*path, name))

    walk(parser, ())
    return sorted(path for path in found if path)


def cases(parser: argparse.ArgumentParser) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {
        "no-argument": [],
        "unknown-command": ["no-such-command"],
        "unknown-option": ["--no-such-option"],
        "help": ["--help"],
    }
    for path in leaf_paths(parser):
        result["help " + " ".join(path)] = [*path, "--help"]
    return result


def capture(main: Callable[[list[str]], int], argv: list[str]) -> Entry:
    out, err = io.StringIO(), io.StringIO()
    previous = os.environ.get("COLUMNS")
    os.environ["COLUMNS"] = COLUMNS
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = main(argv)
            except SystemExit as exit_:
                code = exit_.code if isinstance(exit_.code, int) else 1
    finally:
        if previous is None:
            os.environ.pop("COLUMNS", None)
        else:
            os.environ["COLUMNS"] = previous
    return {"argv": argv, "exit_code": code, "stdout": out.getvalue(), "stderr": err.getvalue()}


def orchestra_main(argv: list[str]) -> int:
    return orchestra_cli.main(argv)


def canon_main(argv: list[str]) -> int:
    return canon_cli.main(argv)


TARGETS: dict[str, tuple[Callable[[], argparse.ArgumentParser], Callable[[list[str]], int]]] = {
    "orchestra": (orchestra_cli.build_parser, orchestra_main),
    "canon": (canon_cli.build_parser, canon_main),
}


def golden_path(target: str) -> Path:
    directory = _ORCHESTRA_GOLDEN_DIR if target == "orchestra" else _CANON_GOLDEN_DIR
    return directory / f"{target}.py{sys.version_info.major}{sys.version_info.minor}.json"


def load_golden(target: str) -> dict[str, Entry]:
    return json.loads(golden_path(target).read_text())


def generate(target: str) -> dict[str, Entry]:
    build, main = TARGETS[target]
    return {name: capture(main, argv) for name, argv in cases(build()).items()}


if __name__ == "__main__":
    for name in TARGETS:
        path = golden_path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(generate(name), indent=1, sort_keys=True) + "\n")
